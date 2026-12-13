<script setup>
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Edit, Delete } from '@element-plus/icons-vue'
import { groupsForFeature } from '@/config/presetGroups'
import { assertDraftWritable, draftKeys, getDraft } from '@/utils/workspace'
import { applyConfiguration, readPresets, safeConfiguration } from '@/utils/parameters'

const props = defineProps({
  tool: { type: String, required: true },
  activeFeature: { type: String, default: '' }
})

const available = computed(() => groupsForFeature(props.tool, props.activeFeature).filter(({ key }) => draftKeys.value.includes(key)))
const selected = ref('')
const group = computed(() => available.value.find((entry) => entry.key === selected.value) || available.value[0])
const storageKey = computed(() => {
  const match = group.value
  return match ? 'ppx-presets:' + match.key + (match.scope ? ':' + match.scope : '') : ''
})
const parameters = () => {
  const draft = getDraft(group.value.key)
  return group.value.scope ? draft[group.value.scope] : draft
}
const presetName = ref('')
const presets = ref([])
const problem = ref('')
const load = () => {
  problem.value = ''
  presets.value = []
  if (!storageKey.value) return
  try {
    const raw = localStorage.getItem(storageKey.value)
    const { key, legacy, scope } = group.value
    if (raw !== null) presets.value = readPresets(raw)
    else if (scope) {
      presets.value = readPresets(localStorage.getItem('ppx-presets:' + key))
        .filter((item) => item.value[scope])
        .map((item) => ({ name: item.name, value: item.value[scope] }))
    } else if (legacy) presets.value = readPresets(localStorage.getItem('ppx-presets:' + legacy))
  } catch {
    problem.value = '无法读取本机预设，已保留原记录。'
  }
}

watch(
  [() => props.tool, () => props.activeFeature],
  () => {
    selected.value = ''
  },
  { flush: 'sync' }
)
watch(
  available,
  (items) => {
    if (!items.some((item) => item.key === selected.value)) selected.value = items[0]?.key || ''
  },
  { immediate: true }
)
watch(
  storageKey,
  () => {
    presetName.value = ''
    load()
  },
  { immediate: true }
)

function persist(key, next, message) {
  if (key !== storageKey.value || problem.value) return
  try {
    localStorage.setItem(key, JSON.stringify(next))
    presets.value = next
    presetName.value = ''
    ElMessage.success(message)
  } catch {
    ElMessage.error('本机存储空间不足或不可写，预设未更改')
  }
}
async function save() {
  const key = storageKey.value
  const name = presetName.value.trim()
  if (!name || !key || problem.value) return
  const value = safeConfiguration(parameters())
  if (!Object.keys(value).length) return ElMessage.info('当前没有可保存的参数')
  if (presets.value.some((item) => item.name === name)) {
    try {
      await ElMessageBox.confirm('要用当前参数更新「' + name + '」吗？', '已有同名预设', { confirmButtonText: '更新预设', cancelButtonText: '取消' })
    } catch {
      return
    }
  }
  persist(key, [{ name, value }, ...presets.value.filter((item) => item.name !== name)], '已保存预设「' + name + '」')
}

function apply(preset) {
  if (!Object.keys(preset.value).length) return ElMessage.info('这份预设中没有可复用的参数')
  const { key, scope } = group.value
  try {
    assertDraftWritable(getDraft(key), 'preset', preset.value, scope)
  } catch (error) {
    return ElMessage.warning(error.message || '当前操作尚未完成，请稍后再套用预设')
  }
  applyConfiguration(parameters(), preset.value)
  ElMessage.success('已应用「' + preset.name + '」，请核对参数')
}

async function rename(preset) {
  const key = storageKey.value
  try {
    const { value } = await ElMessageBox.prompt('输入新名称', '重命名预设', {
      inputValue: preset.name,
      confirmButtonText: '保存',
      cancelButtonText: '取消',
      inputValidator: (value) => {
        const name = value?.trim()
        if (!name || name.length > 60) return '请输入 1 到 60 个字符'
        if (presets.value.some((item) => item !== preset && item.name === name)) return '名称已被使用'
        return true
      }
    })
    persist(
      key,
      presets.value.map((item) => (item === preset ? { ...item, name: value.trim() } : item)),
      '预设已重命名'
    )
  } catch {
    /* 取消不写入 */
  }
}
async function remove(preset) {
  const key = storageKey.value
  try {
    await ElMessageBox.confirm('删除「' + preset.name + '」后，当前参数和文件选择仍会保留。', '删除预设', {
      type: 'warning',
      confirmButtonText: '删除',
      cancelButtonText: '取消'
    })
    persist(
      key,
      presets.value.filter((item) => item !== preset),
      '预设已删除'
    )
  } catch {
    /* 取消不写入 */
  }
}
</script>

<template>
  <el-popover v-if="group" placement="bottom-end" :width="352" trigger="click" @show="load">
    <template #reference><el-button size="small" text>参数预设</el-button></template>
    <div class="presets">
      <el-select v-if="available.length > 1" v-model="selected" aria-label="预设所属功能">
        <el-option v-for="item in available" :key="item.key" :value="item.key" :label="item.label" />
      </el-select>
      <strong v-else>{{ group.label }}</strong>
      <p>仅保存常用选项。套用后保留当前文件，不会自动运行。</p>
      <el-input v-model="presetName" placeholder="为当前参数命名" aria-label="预设名称" :disabled="!!problem" maxlength="60" @keyup.enter="save">
        <template #append><el-button :disabled="!!problem || !presetName.trim()" @click="save">保存</el-button></template>
      </el-input>
      <el-alert v-if="problem" :title="problem" type="warning" :closable="false" />
      <p v-else-if="!presets.length">尚未保存预设</p>
      <div v-else class="saved">
        <div v-for="preset in presets" :key="preset.name" class="preset">
          <button type="button" class="apply" :title="'套用 ' + preset.name" @click="apply(preset)">{{ preset.name }}</button>
          <el-button text size="small" title="重命名" :aria-label="'重命名 ' + preset.name" :icon="Edit" @click="rename(preset)" />
          <el-button text size="small" title="删除" :aria-label="'删除 ' + preset.name" :icon="Delete" @click="remove(preset)" />
        </div>
      </div>
    </div>
  </el-popover>
</template>

<style scoped>
.presets {
  display: grid;
  gap: 10px;
  padding: 4px;
}
.presets p {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: var(--ppx-text-muted);
}
.saved {
  max-height: min(38vh, 290px);
  overflow: auto;
}
.preset {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 3px;
  border-top: 1px solid var(--ppx-glass-border);
}
.preset .el-button {
  margin-left: 0;
}
.apply {
  padding: 10px 3px;
  border: 0;
  background: transparent;
  text-align: left;
  color: var(--el-color-primary);
  cursor: pointer;
  font: inherit;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.apply:hover {
  text-decoration: underline;
}
</style>
