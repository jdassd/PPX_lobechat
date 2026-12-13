<script setup>
import { computed, getCurrentInstance, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import SourceConversion from './SourceConversion.vue'
import { droppedFiles } from '../../utils/fileDrop'
import { planResultHandoff } from '../../utils/resultRouting.mjs'
import { consumeIncomingFiles, currentIncomingAssets as incomingAssets, incomingRouteId, mergeFileQueue } from '../../utils/workspace'

const props = defineProps({
  label: { type: String, default: '' },
  description: { type: String, default: '' },
  files: { type: Array, default: () => [] },
  selection: { type: Array, default: null },
  buttonText: { type: String, default: '选择文件' },
  placeholder: { type: String, default: '尚未选择' },
  maxDisplay: { type: Number, default: 8 },
  removable: { type: Boolean, default: false },
  incomingRoute: { type: String, default: '' },
  disabled: Boolean,
  sortable: { type: Boolean, default: true },
  analyzeDroppedFiles: Boolean,
  hidePicker: Boolean
})
const emit = defineEmits(['select', 'remove', 'update:files', 'update:selection'])
const instance = getCurrentInstance()
const managed = computed(() => Boolean(instance.vnode.props?.['onUpdate:files']))
const page = ref(1)
// A parent that also acts on the checked files owns their selection. Other
// queues retain their existing local selection for removal and conversion.
const localSelection = ref([])
const selected = computed({
  get: () => props.selection ?? localSelection.value,
  set: (paths) => {
    if (props.selection == null) localSelection.value = paths
    else emit('update:selection', paths)
  }
})
const dragPath = ref('')
const dragOver = ref(false)
const pathOf = (file) => (typeof file === 'string' ? file : file?.path || '')
const nameOf = (file) => file?.filename || file?.name || pathOf(file).split(/[\\/]/).pop()
const size = computed(() => Math.max(4, Math.min(50, props.maxDisplay)))
const offset = computed(() => (page.value - 1) * size.value)
const displayFiles = computed(() => props.files.slice(offset.value, offset.value + size.value))
const editable = computed(() => managed.value && !props.disabled)
const canSort = computed(() => editable.value && props.sortable)
const selectedPaths = computed(() => new Set(selected.value))
const canConvert = computed(() => ['pdf/merge', 'word/merge', 'word/replace'].includes(props.incomingRoute))
const conversionFiles = computed(() => (selected.value.length ? props.files.filter((file) => selectedPaths.value.has(pathOf(file))) : props.files))
const collator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' })
const sortFiles = (order) => {
  if (!canSort.value) return
  const files = [...props.files]
  if (order === 'reverse') files.reverse()
  else files.sort((left, right) => collator.compare(nameOf(left), nameOf(right)) * (order === 'asc' ? 1 : -1))
  page.value = 1
  emit('update:files', files)
}
const removeSelected = () => {
  if (!editable.value) return
  emit(
    'update:files',
    props.files.filter((file) => !selectedPaths.value.has(pathOf(file)))
  )
}
let dropVersion = 0
watch(
  [() => props.incomingRoute, () => props.disabled],
  () => {
    dropVersion++
  },
  { flush: 'sync' }
)
watch(
  () => props.files.map(pathOf),
  (paths, previous) => {
    // Allow consecutive appends, but ignore pending drops after a queue reset.
    if (previous.some((path, index) => path !== paths[index])) dropVersion++
    page.value = Math.min(page.value, Math.max(1, Math.ceil(paths.length / size.value)))
    if (props.selection == null && localSelection.value.length) {
      const live = new Set(paths)
      localSelection.value = localSelection.value.filter((path) => live.has(path))
    }
  }
)
const move = (file, delta) => {
  if (!canSort.value) return
  const result = [...props.files]
  const from = result.findIndex((item) => pathOf(item) === pathOf(file))
  const to = from + delta
  if (from < 0 || to < 0 || to >= result.length || !delta) return
  result.splice(to, 0, result.splice(from, 1)[0])
  page.value = Math.floor(to / size.value) + 1
  emit('update:files', result)
}
const drop = (file) => {
  const from = props.files.findIndex((item) => pathOf(item) === dragPath.value)
  const to = props.files.findIndex((item) => pathOf(item) === pathOf(file))
  dragPath.value = ''
  if (from >= 0) move(props.files[from], to - from)
}
const onDragOver = (event) => {
  if (editable.value && !dragPath.value && event.dataTransfer?.types?.includes('Files')) {
    dragOver.value = true
  }
}
const appendFiles = (accepted, total = accepted.length) => {
  const files = mergeFileQueue(props.files, accepted)
  const added = files.length - props.files.length
  const updated = props.files.reduce((count, file, index) => count + Number(files[index] !== file), 0)
  if (files !== props.files) emit('update:files', files)
  const skipped = total - added - updated
  if (updated || skipped) {
    const changes = []
    if (added) changes.push('已添加 ' + added + ' 个文件')
    if (updated) changes.push('已更新队列中 ' + updated + ' 个文件的任务来源')
    if (skipped) changes.push('已跳过 ' + skipped + ' 个重复或格式不符的文件')
    ElMessage.info(changes.join('，'))
  }
}
const onDropExternal = async (event) => {
  dragOver.value = false
  if (!editable.value || !event.dataTransfer?.files?.length) return
  const version = dropVersion
  const dropped = await droppedFiles(event)
  if (!editable.value || version !== dropVersion || !dropped.length) return
  const accepted = props.incomingRoute && !props.analyzeDroppedFiles ? planResultHandoff(dropped, props.incomingRoute).assets : dropped
  appendFiles(accepted, dropped.length)
}
const remove = (file) => {
  if (managed.value)
    emit(
      'update:files',
      props.files.filter((item) => pathOf(item) !== pathOf(file))
    )
  else emit('remove', file)
}
const acceptIncoming = () => {
  if (!editable.value) return
  const files = consumeIncomingFiles(props.incomingRoute)
  if (files.length) appendFiles(files)
}
const matchingIncoming = computed(() => Boolean(managed.value && props.incomingRoute && incomingRouteId.value === props.incomingRoute && incomingAssets.value.length))
</script>

<template>
  <div class="file-selector" :class="{ 'drag-over': dragOver }" @dragover.prevent="onDragOver" @dragleave="dragOver = false" @drop.prevent="onDropExternal">
    <div v-if="!hidePicker" class="selector-head">
      <div>
        <strong>{{ label }}</strong>
        <p v-if="description">{{ description }}</p>
      </div>
      <div class="selector-actions">
        <SourceConversion v-if="canConvert && files.length" :files="conversionFiles" :selected="!!selected.length" :disabled="disabled" />
        <el-button v-if="!matchingIncoming" size="small" :disabled="disabled" @click="emit('select')">{{ files.length && managed ? '追加文件' : buttonText }}</el-button>
      </div>
    </div>
    <el-button v-if="matchingIncoming" :disabled="disabled" type="primary" plain size="small" :aria-label="'使用上一步结果：' + incomingAssets.length + ' 个文件'" @click="acceptIncoming">使用上一步的 {{ incomingAssets.length }} 个结果</el-button>
    <div v-if="managed && files.length > 1" class="queue-tools">
      <el-checkbox :disabled="disabled" :model-value="selected.length === files.length" :indeterminate="selected.length > 0 && selected.length < files.length" @change="selected = $event ? files.map(pathOf) : []">全选 {{ files.length }} 个文件</el-checkbox>
      <el-button v-if="selected.length" size="small" text :disabled="disabled" @click="removeSelected">移除所选 {{ selected.length }}</el-button>
      <el-dropdown v-if="sortable" trigger="click" :disabled="disabled" @command="sortFiles">
        <el-button size="small" text :disabled="disabled">调整顺序 ▾</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item command="asc">文件名升序（1、2、10）</el-dropdown-item>
            <el-dropdown-item command="desc">文件名降序</el-dropdown-item>
            <el-dropdown-item command="reverse" divided>颠倒当前顺序</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
    </div>
    <el-checkbox-group v-model="selected" :disabled="disabled">
      <div v-for="(file, index) in displayFiles" :key="pathOf(file)" class="queue-row" :draggable="canSort" @dragstart="dragPath = pathOf(file)" @dragend="dragPath = ''" @dragover.prevent @drop.prevent="drop(file)">
        <span v-if="managed && files.length > 1" class="position">{{ offset + index + 1 }}</span>
        <el-checkbox v-if="managed" :value="pathOf(file)" :label="pathOf(file)"
          ><span class="sr-only">选择 {{ pathOf(file) || nameOf(file) }}</span></el-checkbox
        >
        <div class="file-name">
          <strong :title="nameOf(file)">{{ nameOf(file) }}</strong
          ><small :title="pathOf(file)">{{ pathOf(file) }}</small>
        </div>
        <slot name="options" :file="file" />
        <el-button v-if="managed && sortable && files.length > 1" :disabled="disabled || offset + index === 0" text size="small" :aria-label="'上移 ' + nameOf(file)" @click="move(file, -1)">↑</el-button>
        <el-button v-if="managed && sortable && files.length > 1" :disabled="disabled || offset + index === files.length - 1" text size="small" :aria-label="'下移 ' + nameOf(file)" @click="move(file, 1)">↓</el-button>
        <el-button v-if="removable || managed" :disabled="disabled" text size="small" :aria-label="'移除 ' + nameOf(file)" @click="remove(file)">移除</el-button>
      </div>
    </el-checkbox-group>
    <el-pagination v-if="files.length > size" v-model:current-page="page" :total="files.length" :page-size="size" small layout="prev, pager, next, total" />
    <slot v-if="!files.length" name="empty"
      ><span class="empty">{{ placeholder }}</span></slot
    >
  </div>
</template>

<style scoped>
.file-selector {
  container-type: inline-size;
  padding: 12px 16px;
  border: 1px dashed var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  background: var(--ppx-bg-base);
  transition:
    border-color var(--ppx-transition-fast),
    background var(--ppx-transition-fast);
}
.file-selector.drag-over {
  border-color: var(--accent);
  background: var(--ppx-bg-hover);
}
.selector-actions,
.selector-head,
.queue-tools,
.queue-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.selector-actions,
.selector-head,
.queue-tools {
  flex-wrap: wrap;
  justify-content: space-between;
  margin-bottom: 8px;
}
.queue-tools :deep(.el-dropdown) {
  margin-left: auto;
}
.queue-row :deep(.el-button + .el-button) {
  margin-left: 0;
}
.position {
  color: var(--ppx-text-muted);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  min-width: 2ch;
}
@container (max-width: 520px) {
  .queue-row {
    flex-wrap: wrap;
    gap: 4px;
  }
  .queue-row .file-name {
    flex: 1 0 50%;
  }
}
.selector-head p,
.empty {
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.queue-row {
  padding: 6px 0;
  border-top: 1px solid var(--ppx-glass-border);
}
.file-name {
  flex: 1;
  min-width: 0;
  font-size: 12px;
}
.file-name strong,
.file-name small {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.file-name small {
  color: var(--ppx-text-muted);
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
}
</style>
