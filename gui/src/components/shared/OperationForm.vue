<script setup>
import { computed, ref, watch, onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { callApiRaw } from '../../utils/pyapi'
import MappingEditor from './MappingEditor.vue'
import OperationFileList from './OperationFileList.vue'
import OperationRules from './OperationRules.vue'
import { referenceOptions } from '@/utils/workflowResults.mjs'
const props = defineProps({ stepInput: { type: String, default: '' }, modelValue: { type: String, default: '{}' }, fields: { type: Array, default: () => [] }, previous: { type: Array, default: () => [] }, disabled: { type: Boolean, default: false } })
const emit = defineEmits(['update:modelValue', 'request-input'])
const advanced = ref(false)
const showMore = ref(false)
const error = ref('')
const jsonDrafts = ref({})
const availableReferences = computed(() => Object.fromEntries(props.fields.map((field) => [field.name, referenceOptions(props.previous, field)])))
let revision = 0
const fieldSchema = computed(() => JSON.stringify(props.fields))
watch(fieldSchema, () => {
  jsonDrafts.value = {}
})
watch(
  () => [props.modelValue, props.disabled, fieldSchema.value],
  () => {
    revision += 1
    try {
      const parsed = JSON.parse(props.modelValue || '{}')
      if (parsed && !Array.isArray(parsed) && typeof parsed === 'object') error.value = ''
    } catch {
      /* Preserve the current editing error until valid input arrives. */
    }
  },
  { flush: 'sync' }
)
onBeforeUnmount(() => {
  revision += 1
})
const values = computed(() => {
  try {
    const parsed = JSON.parse(props.modelValue || '{}')
    return parsed && !Array.isArray(parsed) && typeof parsed === 'object' ? parsed : {}
  } catch {
    return {}
  }
})
const set = (name, value) => {
  if (!props.disabled) emit('update:modelValue', JSON.stringify({ ...values.value, [name]: value }, null, 2))
}
const isBinding = (value) => typeof value === 'string' && /^\{\{\s*(?:input|steps|watch)(?:\.[\p{L}\p{N}_-]+)*\s*\}\}$/u.test(value)
const isReference = (field) => isBinding(values.value[field.name])
const numberValue = (field) => {
  const value = display(field)
  return value === '' || value == null ? undefined : Number(value)
}
const display = (field) => {
  const value = values.value[field.name] ?? field.default ?? (field.type === 'boolean' ? false : '')
  if (field.ignoreCase && typeof value === 'string' && !isReference(field)) {
    const normalized = value.toLowerCase()
    if (['origin', 'original', 'source'].includes(normalized) && field.options?.some((option) => option.value === 'copy')) return 'copy'
    return normalized
  }
  return value
}
const selectOptions = (field) => {
  if (field.initial === 'fields' && display(field) !== 'legacy') return field.options.filter((option) => option.value !== 'legacy')
  return field.options
}
const isRequired = (field) => field.required || (field.name === 'keyColumns' && ['fields', 'keys'].includes(values.value.compareMode))
const inheritedHeader = computed(() => {
  const field = props.fields.find((item) => item.name === 'headerRow')
  return field && props.stepInput ? display(field) || 1 : null
})
const headerHint = computed(() => {
  if (inheritedHeader.value == null) return '使用步骤的默认表头行'
  if (isBinding(inheritedHeader.value)) return '使用 ' + inheritedHeader.value
  return '跟随默认值（第 ' + inheritedHeader.value + ' 行）'
})
const headerOverride = () => {
  const row = Number(inheritedHeader.value)
  return Number.isInteger(row) && row >= 1 && row <= 1048576 ? row : 1
}
const supportsEditor = (field) => {
  const rows = display(field)
  if (!field.editor || !Array.isArray(rows)) return false
  return rows.every((row) => row && typeof row === 'object' && !Array.isArray(row) && (field.editor !== 'textRules' || (!row.flags && ['multiline', 'caseSensitive', 'enabled', 'wholeWord', 'regex'].every((key) => row[key] == null || typeof row[key] === 'boolean') && (row.limit == null || Number.isFinite(Number(row.limit))))) && (field.editor !== 'sortLevels' || !row.order || ['asc', 'desc'].includes(row.order)))
}
const position = (field) => {
  if (field.required || ['directory', 'sourceDir'].includes(field.name)) return 0
  if (['mode', 'rule', 'operation', 'compareMode', 'watermarkType', 'template', 'direction', 'targetFormat', 'pageSize'].includes(field.name)) return 1
  if (field.advanced) return 4
  return ['outputDir', 'outputName', 'outputPath', 'targetDir'].includes(field.name) ? 3 : 2
}
const applicable = computed(() => {
  const index = new Map(props.fields.map((field) => [field.name, field]))
  return props.fields
    .filter((field) => {
      if (field.legacy && !values.value[field.name]) return false
      return Object.entries(field.when || {}).every(([key, expected]) => {
        const controller = index.get(key)
        return !controller || isReference(controller) || (Array.isArray(expected) ? expected.includes(display(controller)) : display(controller) === expected)
      })
    })
    .sort((a, b) => position(a) - position(b))
})
const more = computed(() => applicable.value.filter((field) => field.advanced))
const visible = computed(() => applicable.value.filter((field) => showMore.value || !field.advanced))
function reveal(name) {
  if (error.value) {
    advanced.value = true
    return
  }
  const field = applicable.value.find((item) => item.name === name)
  if (!field) return
  advanced.value = false
  if (field.advanced) showMore.value = true
}
defineExpose({ reveal })
const dateValue = (field) => {
  const value = Number(display(field))
  return Number.isFinite(value) && value > 0 ? new Date(value * 1000) : null
}
const fileRows = (field) => {
  const value = display(field)
  return Array.isArray(value) ? value : value ? [value] : []
}
const hasFileRows = (field) => field.type === 'files' && (field.pageRanges || fileRows(field).some((item) => item && typeof item === 'object'))
const choose = async (field) => {
  if (props.disabled) return
  const requestRevision = revision
  try {
    if (['directory', 'directories'].includes(field.type)) {
      const directory = await callApiRaw('system_pySelectDirDialog', '')
      if (props.disabled || revision !== requestRevision) return
      if (directory) set(field.name, field.type === 'directories' ? [...new Set([...fileRows(field), directory])] : directory)
    } else {
      const multiple = ['files', 'paths', 'tables'].includes(field.type)
      const files = await callApiRaw('system_pyCreateFileDialog', ['全部文件 (*.*)'], '', multiple)
      if (props.disabled || revision !== requestRevision) return
      if (!files?.length) return
      const current = fileRows(field)
      if (field.type === 'tables') set(field.name, [...current, ...files.map((file) => ({ path: file.path, sheet: '', fieldMapping: {} }))])
      else if (field.pageRanges) set(field.name, [...current, ...files.map((file) => file.path)])
      else if (['files', 'paths'].includes(field.type)) set(field.name, [...new Set([...current, ...files.map((file) => file.path)])])
      else if (files.length === 1) set(field.name, files[0].path)
      else ElMessage.warning('该参数只能接收一个文件，请重新选择')
    }
  } catch (err) {
    ElMessage.error(err.message)
  }
}
const reference = (field, binding) => {
  if (props.disabled) return
  set(field.name, binding || (field.initial ?? field.default ?? (['files', 'list', 'paths', 'directories', 'tables'].includes(field.type) ? [] : '')))
}
const editJson = (value) => {
  if (props.disabled) return
  emit('update:modelValue', value)
  try {
    const parsed = JSON.parse(value)
    error.value = parsed && !Array.isArray(parsed) && typeof parsed === 'object' ? '' : '参数必须是对象'
  } catch {
    error.value = 'JSON 尚未完整，请修正后保存'
  }
}
const editObject = (field, value) => {
  let parsed
  try {
    parsed = JSON.parse(value || (field.jsonType === 'array' ? '[]' : '{}'))
    error.value = ''
  } catch {
    parsed = value
  }
  // Keep the user's spacing and caret stable while still submitting the latest
  // value (including invalid JSON) for validation instead of the previous rules.
  jsonDrafts.value[field.name] = { text: value, stamp: JSON.stringify(parsed) }
  set(field.name, parsed)
}
const jsonText = (field) => {
  const value = display(field)
  const draft = jsonDrafts.value[field.name]
  return draft?.stamp === JSON.stringify(value) ? draft.text : typeof value === 'string' ? value : JSON.stringify(value, null, 2)
}
const jsonFieldError = (field) => {
  const value = values.value[field.name]
  if (field.type !== 'json' || value == null || isReference(field)) return ''
  if (field.jsonType === 'array' && !Array.isArray(value)) return '请填写 JSON 列表，例如 ' + (field.example || '[{"search":"原文","replace":"新文"}]')
  if (typeof value !== 'object') return '请填写合法的 JSON 对象或列表'
  return ''
}
const updateTable = (field, index, key, value) =>
  set(
    field.name,
    (values.value[field.name] || []).map((table, position) => (position === index ? { ...table, [key]: value } : table))
  )
const removeTable = (field, index) =>
  set(
    field.name,
    (values.value[field.name] || []).filter((_, position) => position !== index)
  )
</script>

<template>
  <div class="operation-form">
    <div class="form-mode">
      <el-switch v-if="more.length && !advanced" v-model="showMore" :active-text="'更多参数（' + more.length + '）'" :disabled="disabled" />
      <el-switch v-model="advanced" active-text="高级 JSON 编辑" :disabled="disabled" />
    </div>
    <el-input v-if="advanced" :model-value="modelValue" type="textarea" :rows="8" :disabled="disabled" @update:model-value="editJson" />
    <el-alert v-if="error" :title="error" type="warning" :closable="false" />
    <el-form v-else-if="!advanced" label-position="top" :disabled="disabled">
      <el-form-item v-for="field in visible" :key="field.name" :label="field.label" :data-field-name="field.name" :data-field-type="field.type">
        <template #label>
          {{ field.label }}
          <small v-if="isRequired(field)" class="field-error">必填</small>
          <small v-if="['files', 'paths', 'directories', 'list', 'tables', 'json'].includes(field.type) && Array.isArray(values[field.name])" class="item-count">{{ values[field.name].length }} 项</small>
          <el-button v-if="isReference(field)" text type="primary" size="small" :disabled="disabled" @click.prevent="reference(field, '')">取消引用</el-button>
          <el-button v-else-if="stepInput && field.type !== 'password'" text type="primary" size="small" :disabled="disabled" @click.prevent="emit('request-input', field)">设为运行输入</el-button>
        </template>
        <div class="field-value">
          <el-input v-if="isReference(field)" :model-value="display(field)" readonly />
          <template v-else-if="['file', 'files', 'directory', 'directories', 'paths'].includes(field.type)">
            <OperationFileList v-if="hasFileRows(field)" :model-value="fileRows(field)" :page-ranges="field.pageRanges" :conversion="field.conversion" :disabled="disabled" @update:model-value="set(field.name, $event)" />
            <el-input v-else :model-value="Array.isArray(display(field)) ? display(field).join('\n') : display(field)" :type="['files', 'directories', 'paths'].includes(field.type) ? 'textarea' : 'text'" :rows="2" placeholder="选择文件或目录" @update:model-value="set(field.name, ['files', 'directories', 'paths'].includes(field.type) ? $event.split(/\r?\n/).filter(Boolean) : $event)" />
            <el-button :disabled="disabled" @click="choose(field)">{{ Array.isArray(display(field)) && display(field).length ? '追加' : '选择' }}</el-button>
            <el-button v-if="field.type === 'paths'" :disabled="disabled" @click="choose({ ...field, type: 'directories' })">添加目录</el-button>
          </template>
          <!-- This Element Plus version writes aria-disabled only at mount. Remount
               numeric controls on lock changes so their accessible state stays current. -->
          <el-date-picker v-else-if="field.type === 'datetime'" type="datetime" :model-value="dateValue(field)" placeholder="不限" clearable @update:model-value="set(field.name, $event ? Math.floor($event.getTime() / 1000) : undefined)" />
          <el-input v-else-if="field.timecode" :model-value="display(field)" :aria-label="field.label" placeholder="秒数或时分秒，例如 2.5 或 00:00:02.500" clearable @update:model-value="set(field.name, $event)" />
          <el-input-number v-else-if="field.type === 'number'" :key="disabled ? 'locked-number' : 'editable-number'" :disabled="disabled" :min="field.min" :max="field.max" :step="field.step ?? 1" :precision="field.integer ? 0 : undefined" :model-value="numberValue(field)" @update:model-value="set(field.name, $event)" />
          <el-switch v-else-if="field.type === 'boolean'" :model-value="Boolean(display(field))" @update:model-value="set(field.name, $event)" />
          <el-select v-else-if="field.type === 'select'" :model-value="display(field)" @update:model-value="set(field.name, $event)"><el-option v-for="option in selectOptions(field)" :key="typeof option === 'object' ? option.value : option" :label="typeof option === 'object' ? option.label : option" :value="typeof option === 'object' ? option.value : option" /></el-select>
          <el-input v-else-if="field.type === 'textarea'" :model-value="jsonText(field)" type="textarea" :rows="4" :placeholder="field.example || '输入待处理的内容'" @update:model-value="set(field.name, $event)" />
          <el-input v-else-if="field.type === 'list'" :model-value="Array.isArray(display(field)) ? display(field).join('\n') : display(field)" type="textarea" :rows="2" placeholder="每行一个值" @update:model-value="set(field.name, $event.split(/\r?\n/).filter(Boolean))" />
          <MappingEditor v-else-if="['mapping', 'mapping-number'].includes(field.type)" :model-value="values[field.name] || {}" :disabled="disabled" :numeric="field.type === 'mapping-number'" :key-label="field.keyLabel" :value-label="field.valueLabel" @update:model-value="set(field.name, $event)" />
          <div v-else-if="field.type === 'tables' && Array.isArray(display(field)) && display(field).every((row) => row && typeof row === 'object' && !Array.isArray(row))" class="table-parameters">
            <div v-for="(table, index) in values[field.name] || []" :key="index" class="table-parameter">
              <el-input :model-value="table.path" :aria-label="'第 ' + (index + 1) + ' 个表格路径'" placeholder="工作簿路径或变量" @update:model-value="updateTable(field, index, 'path', $event)" />
              <el-input :model-value="table.sheet" :aria-label="'第 ' + (index + 1) + ' 个表格的工作表名称'" placeholder="工作表名称，留空使用活动工作表" @update:model-value="updateTable(field, index, 'sheet', $event)" />
              <div class="table-header">
                <span>表头所在行</span>
                <template v-if="table.headerRow != null && table.headerRow !== ''">
                  <code v-if="isBinding(table.headerRow)">{{ table.headerRow }}</code>
                  <el-input-number v-else :key="disabled ? 'locked-header' : 'editable-header'" :aria-label="'第 ' + (index + 1) + ' 个表格的表头所在行'" :disabled="disabled" :model-value="Number(table.headerRow)" :min="1" :max="1048576" :precision="0" @update:model-value="updateTable(field, index, 'headerRow', $event ?? undefined)" />
                  <el-button text type="primary" :disabled="disabled" @click="updateTable(field, index, 'headerRow', undefined)">恢复默认</el-button>
                </template>
                <template v-else>
                  <small class="field-description">{{ headerHint }}</small>
                  <el-button text type="primary" :disabled="disabled" @click="updateTable(field, index, 'headerRow', headerOverride())">单独设置</el-button>
                </template>
              </div>
              <MappingEditor :disabled="disabled" :model-value="table.fieldMapping || {}" @update:model-value="updateTable(field, index, 'fieldMapping', $event)" />
              <el-button :disabled="disabled" text @click="removeTable(field, index)">移除表格</el-button>
            </div>
            <el-button :disabled="disabled" @click="choose(field)">添加表格文件</el-button>
          </div>
          <el-input v-else-if="field.type === 'tables'" :model-value="jsonText(field)" type="textarea" :rows="4" placeholder="工作表列表格式有误，请使用 JSON 列表" @update:model-value="editObject(field, $event)" />
          <OperationForm v-else-if="field.type === 'object'" :model-value="JSON.stringify(values[field.name] || {})" :fields="field.fields || []" :previous="previous" :disabled="disabled" @update:model-value="editObject(field, $event)" />
          <OperationRules v-else-if="field.type === 'json' && supportsEditor(field)" :editor="field.editor" :model-value="display(field)" :disabled="disabled" @update:model-value="set(field.name, $event)" />
          <el-input v-else-if="field.type === 'json'" :model-value="jsonText(field)" type="textarea" :rows="4" :placeholder="field.example || (field.jsonType === 'array' ? '填写 JSON 列表' : '填写 JSON 对象或列表')" @update:model-value="editObject(field, $event)" />
          <el-input v-else :model-value="typeof display(field) === 'object' ? JSON.stringify(display(field)) : display(field)" :type="field.type === 'password' ? 'password' : 'text'" :show-password="field.type === 'password'" @update:model-value="set(field.name, $event)" />
          <el-select v-if="previous.length && (availableReferences[field.name]?.length || isReference(field))" :model-value="typeof values[field.name] === 'string' && values[field.name].startsWith('{{steps.') ? values[field.name] : undefined" :disabled="disabled || !availableReferences[field.name]?.length" :placeholder="availableReferences[field.name]?.length ? '选择前序结果字段' : '无兼容的前序结果'" clearable filterable class="reference" @change="reference(field, $event)">
            <el-option v-for="option in availableReferences[field.name] || []" :key="option.value" :value="option.value" :label="option.label" :title="option.description" />
          </el-select>
        </div>
        <small v-if="field.description" class="field-description">{{ field.description }}</small>
        <small v-if="field.timecode && field.label.startsWith('结束')" class="field-description">留空或填 0 保留到媒体末尾。</small>
        <small v-if="field.name === 'compareMode' && display(field) === 'legacy'" class="field-description">旧流程未指定主键时使用首个匹配列。仅主键匹配时不会比较其他列，请核对字段对应。</small>
        <small v-if="jsonFieldError(field)" class="field-error">{{ jsonFieldError(field) }}</small>
      </el-form-item>
      <el-empty v-if="!fields.length" description="此操作无需填写参数，或可在高级编辑中配置兼容参数" :image-size="40" />
    </el-form>
  </div>
</template>
<style scoped>
.item-count {
  margin-left: 8px;
  color: var(--ppx-text-muted);
  font-weight: normal;
}
.field-description {
  color: var(--ppx-text-muted);
  line-height: 1.5;
}
.field-error {
  color: var(--el-color-danger);
  overflow-wrap: anywhere;
}
.form-mode {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 20px;
  justify-content: flex-end;
  margin-bottom: 8px;
}
.field-value {
  display: flex;
  width: 100%;
  gap: 8px;
  align-items: start;
  flex-wrap: wrap;
}
.field-value > .el-input,
.field-value > .el-textarea {
  flex: 1;
  min-width: 0;
}
.reference {
  width: 180px;
  flex-shrink: 0;
}
.operation-form {
  width: 100%;
  min-width: 0;
  box-sizing: border-box;
  padding: 12px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 8px;
}
.table-parameters {
  width: 100%;
  display: grid;
  gap: 12px;
}
.table-parameter {
  display: grid;
  gap: 8px;
  padding: 12px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 8px;
}
.table-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  overflow-wrap: anywhere;
}
</style>
