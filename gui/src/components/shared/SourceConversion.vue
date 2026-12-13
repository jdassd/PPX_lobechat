<script setup>
import { computed, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useResultRoutes } from '@/composables/useResultRoutes'
import { handoffAssets } from '@/utils/workspace'

const props = defineProps({
  files: { type: Array, required: true },
  disabled: Boolean,
  selected: Boolean
})

// Always hand off the original files. Form edits, passwords and preview
// metadata belong to the source tool and must never follow a file.
const assets = computed(() =>
  props.files.map((file) => {
    const path = typeof file === 'string' ? file : file?.path
    if (file?.detachOrigin) return { path, detachOrigin: true }
    const origin = file?.origin
    return origin?.sourceTaskId ? { path, origin: { sourceTaskId: origin.sourceTaskId, sourceAssetPath: origin.sourceAssetPath } } : { path }
  })
)
const { routes, loadCapabilities } = useResultRoutes(assets)
const choices = computed(() => routes.value.filter((route) => route.direction && !route.disabled && !route.skippedCount))
const first = computed(() => choices.value[0])
const count = computed(() => assets.value.length)
const scope = computed(() => (props.selected ? `所选 ${count.value} 份原件` : count.value > 1 ? `${count.value} 份原件` : '原件'))
const hint = computed(() => first.value?.unavailable || '只发送源文件。在转换中心重新选择页码和输出设置，不带入密码或未导出的修改。')
watch(
  () => !!first.value?.route.dependency,
  (needed) => {
    if (needed) loadCapabilities()
  },
  { immediate: true }
)

function send(direction) {
  const choice = choices.value.find((item) => item.direction === direction)
  if (props.disabled || !choice || choice.unavailable) return
  if (!handoffAssets(assets.value, choice.route.id, '', { direction })) ElMessage.warning('文件列表已变化，请重新选择要转换的源文件')
}
</script>

<template>
  <span v-if="first" class="source-conversion" :title="hint">
    <el-button v-if="choices.length === 1" link type="primary" :disabled="disabled || !!first.unavailable" @click="send(first.direction)">{{ scope }}转 PDF</el-button>
    <el-dropdown v-else trigger="click" :disabled="disabled" @command="send">
      <el-button link type="primary" :disabled="disabled" :aria-label="`选择${scope}的转换格式`">{{ scope }}转为 ▾</el-button>
      <template #dropdown>
        <el-dropdown-menu>
          <el-dropdown-item v-for="choice in choices" :key="choice.key" :command="choice.direction" :disabled="!!choice.unavailable" :title="choice.unavailable || hint">{{ choice.route.label }}</el-dropdown-item>
        </el-dropdown-menu>
      </template>
    </el-dropdown>
  </span>
</template>

<style scoped>
.source-conversion {
  display: inline-flex;
  align-items: center;
  vertical-align: middle;
  flex-shrink: 0;
}
</style>
