<script setup>
import { computed, getCurrentInstance, onBeforeUnmount, onDeactivated, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useResultRoutes } from '@/composables/useResultRoutes'
import { callApiRaw, normalizeResult } from '../../utils/pyapi'
import { handoffAssets } from '../../utils/workspace'
import { inspectResults, captureResults } from '@/utils/outputReview'
import { planResultHandoff, userOutputs } from '@/utils/resultRouting.mjs'

const props = defineProps({ assets: { type: Array, default: () => [] }, sourceTaskId: { type: String, default: '' }, recent: Boolean })
const publicResults = computed(() => userOutputs(props.assets))
const capturedId = ref('')
const reviewed = shallowRef([])
const checking = ref(false)
const problem = ref('')
const emit = defineEmits(['sent', 'inspect'])
const query = ref('')
const extension = ref('')
const extensionOf = (asset) =>
  assetName(asset)
    .match(/\.([^.]+)$/)?.[1]
    .toLowerCase() || ''
const extensions = computed(() => [...new Set(usableAssets.value.map(extensionOf).filter(Boolean))].sort())
const matching = computed(() => {
  const keyword = query.value.trim().toLowerCase()
  return reviewed.value.filter(
    (asset) =>
      (!extension.value || extensionOf(asset || {}) === extension.value) &&
      (!keyword ||
        String(asset?.path || '')
          .toLowerCase()
          .includes(keyword))
  )
})
const selectMatching = () => {
  selection.value = [...new Set(matching.value.filter(selectable).map((asset) => asset.path))]
  page.value = 1
}
watch([query, extension], () => {
  page.value = 1
})
const opened = ref(false)
const page = ref(1)
const selection = ref([])
const routeId = ref('')
const explicitRoute = ref(false)
const swapWorkbooks = ref(false)
const pageSize = 20
const selectorId = `handoff-route-${getCurrentInstance().uid}`
const assetName = (asset) => asset.name || (typeof asset.path === 'string' ? asset.path.split(/[\\/]/).pop() : '') || '无效结果'
const selectable = (asset) => typeof asset?.path === 'string' && asset.path.trim() && asset.kind !== 'directory' && asset.exists !== false
const usableAssets = computed(() => reviewed.value.filter(selectable))
const selectedAssets = computed(() => {
  const paths = new Set(selection.value)
  return usableAssets.value.filter((asset) => paths.has(asset.path))
})
const visible = computed(() => matching.value.slice((page.value - 1) * pageSize, page.value * pageSize).map((asset) => asset || {}))
const { routes, capabilities, loadCapabilities } = useResultRoutes(selectedAssets)
const plan = computed(() => {
  const selected = routes.value.find((item) => item.key === routeId.value)
  return selected && { ...planResultHandoff(selectedAssets.value, selected.route.id), ...selected }
})
const workbookPair = computed(() => (plan.value?.route.id === 'excel/compare' && plan.value.assets.length === 2 ? plan.value.assets.map((asset) => asset.path).join('\0') : ''))
watch(workbookPair, () => {
  swapWorkbooks.value = false
})
const outgoing = computed(() => {
  const files = plan.value?.assets || []
  return workbookPair.value && swapWorkbooks.value ? [files[1], files[0]] : files
})
const skippedReasons = computed(() => [...new Set(plan.value?.skipped.map((item) => item.reason) || [])].join('、'))
const selectAll = () => {
  selection.value = [...new Set(usableAssets.value.map((asset) => asset.path))]
  page.value = 1
}
const reviewNotice = computed(() => {
  if (problem.value) return problem.value
  if (reviewed.value.some((file) => file.unverified)) return '部分文件的来源记录已清理或无法核对。重新勾选后会作为普通文件传递。'
  if (reviewed.value.some((file) => file.replaced)) return '部分文件在原位置发生了变化。请先核对，重新勾选后会作为普通文件传递。'
  return ''
})
let revision = 0
const verify = async (initial = false) => {
  if (!opened.value || checking.value) return false
  const serial = ++revision
  const selected = new Set(selection.value)
  checking.value = true
  problem.value = ''
  try {
    const next = await inspectResults(reviewed.value, capturedId.value)
    if (serial !== revision) return false
    reviewed.value = next.assets
    const available = usableAssets.value.filter((asset) => (initial ? !asset.replaced && !asset.unverified : selected.has(asset.path) && !next.changed.has(asset.path)))
    selection.value = [...new Set(available.map((asset) => asset.path))]
    if (!initial && [...next.changed].some((path) => selected.has(path))) {
      ElMessage.warning('已取消选择状态有变化的文件，请核对后再继续')
      return false
    }
    return true
  } catch (error) {
    if (serial === revision) problem.value = error.message || '核对结果失败，请重新核对'
    return false
  } finally {
    if (serial === revision) checking.value = false
  }
}

watch(
  opened,
  (value) => {
    revision++
    checking.value = false
    reviewed.value = []
    selection.value = []
    routeId.value = ''
    explicitRoute.value = false
    swapWorkbooks.value = false
    capturedId.value = ''
    if (!value) return
    emit('inspect')
    query.value = ''
    extension.value = ''
    page.value = 1
    reviewed.value = captureResults(publicResults.value, props.sourceTaskId)
    const id = reviewed.value[0]?.sourceTaskId
    if (id && reviewed.value.every((asset) => asset.sourceTaskId === id)) capturedId.value = id
    loadCapabilities()
    verify(true)
  },
  { flush: 'sync' }
)
watch(
  () => props.sourceTaskId || props.assets[0]?.sourceTaskId,
  (next, previous) => {
    if (opened.value && next !== previous) {
      opened.value = false
      ElMessage.info('结果来源已变化，请重新打开要继续处理的任务')
    }
  },
  { flush: 'sync' }
)
const close = () => {
  opened.value = false
}
onDeactivated(close)
onBeforeUnmount(close)
const chooseRoute = (id) => {
  explicitRoute.value = true
  routeId.value = id
}
watch(routes, (items) => {
  if (!opened.value || explicitRoute.value || items.some((item) => item.key === routeId.value)) return
  // A dependency check temporarily disables tools. Do not replace a video or
  // OCR destination with an unrelated default while that check is in flight.
  const waiting = capabilities.loading && items.some((item) => !item.disabled && item.route.dependency)
  const fallback = items.find((item) => !item.direction && !item.unavailable) || items.find((item) => !item.unavailable)
  routeId.value = waiting ? '' : fallback?.key || ''
})
const openFile = async (asset) => {
  try {
    const response = normalizeResult(await callApiRaw('system_pyOpenFile', asset.path))
    if (!response.ok) ElMessage.error(response.message || '无法打开文件')
  } catch (error) {
    ElMessage.error(error.message || '无法打开文件，请检查文件是否仍在原位置')
  }
}
const send = async () => {
  if (!plan.value?.acceptedCount || plan.value.unavailable || checking.value) return
  const route = routeId.value
  if (!(await verify()) || !opened.value || route !== routeId.value || !plan.value?.acceptedCount || plan.value.unavailable) return
  if (handoffAssets(outgoing.value, plan.value.route.id, '', { direction: plan.value.direction })) {
    opened.value = false
    emit('sent')
  }
}
</script>

<template>
  <el-button v-if="publicResults.length" size="small" @click="opened = true">{{ recent ? '最近结果' : '检查结果 / 继续处理' }}（{{ publicResults.length }}）</el-button>
  <el-dialog v-model="opened" :title="recent ? '此功能最近一次有输出的任务' : '处理结果'" width="min(900px, 94vw)" top="4vh" append-to-body class="ppx-result-dialog" @close="close">
    <div class="selection-tools">
      <span>已选择 {{ selectedAssets.length }} / {{ reviewed.length }} 个结果</span>
      <el-button text size="small" :disabled="checking" @click="selectAll">全选可用文件</el-button>
      <el-button text size="small" :disabled="checking || !selection.length" @click="selection = []">清空选择</el-button>
      <el-button v-if="capturedId" text size="small" :loading="checking" @click="verify(false)">{{ checking ? '正在核对文件' : '重新核对文件' }}</el-button>
    </div>
    <el-alert v-if="reviewNotice" :title="reviewNotice" type="warning" :closable="false" show-icon />
    <div v-if="reviewed.length > pageSize || extensions.length > 1" class="selection-tools asset-filter">
      <el-input v-model="query" placeholder="按文件名或路径筛选" clearable size="small" aria-label="筛选结果文件" />
      <el-select v-if="extensions.length > 1" v-model="extension" placeholder="全部格式" clearable size="small" aria-label="格式筛选">
        <el-option v-for="ext in extensions" :key="ext" :value="ext" :label="'.' + ext" />
      </el-select>
      <el-button text size="small" :disabled="checking" @click="selectMatching">仅选匹配项（{{ matching.filter(selectable).length }}）</el-button>
    </div>
    <p v-if="usableAssets.length < reviewed.length" class="muted">目录、缺失文件和无路径结果不可发送，原结果仍保留在这里。</p>
    <p v-if="!matching.length" class="muted">没有匹配的文件。更改筛选不会取消已选项。</p>
    <el-checkbox-group v-model="selection" :disabled="checking" class="asset-list" aria-label="选择处理结果">
      <div v-for="(asset, index) in visible" :key="index" class="asset">
        <el-checkbox :value="typeof asset.path === 'string' ? asset.path : 'invalid-' + index" :disabled="!selectable(asset)"
          ><span class="asset-name">{{ assetName(asset) }}</span></el-checkbox
        >
        <small :title="asset.path">{{ asset.path }}</small>
        <el-tag v-if="asset.kind === 'directory'" type="info">文件夹</el-tag>
        <el-tag v-else-if="asset.exists === false" type="warning">{{ asset.reason || '文件已移动或删除' }}</el-tag>
        <el-tag v-else-if="asset.unverified" type="info">来源待核对</el-tag>
        <el-tag v-else-if="asset.replaced" type="warning">文件已变更</el-tag>
        <el-button v-if="selectable(asset)" size="small" @click="openFile(asset)">打开</el-button>
      </div>
    </el-checkbox-group>
    <el-pagination v-if="matching.length > pageSize" v-model:current-page="page" :page-size="pageSize" :total="matching.length" layout="prev, pager, next, total" />
    <div class="handoff-options">
      <label :for="selectorId">下一步</label>
      <el-select :id="selectorId" :model-value="plan?.key || ''" filterable aria-label="下一步操作" placeholder="选择兼容操作" :disabled="checking || !routes.length" class="route-select" @update:model-value="chooseRoute">
        <el-option v-for="item in routes" :key="item.key" :label="item.route.label + ' · ' + item.acceptedCount + ' 个文件'" :value="item.key" :disabled="!!item.unavailable">
          <span>{{ item.route.label }} · {{ item.acceptedCount }} 个文件</span><small class="route-status">{{ item.unavailable || item.toolName }}</small>
        </el-option>
      </el-select>
      <el-button text size="small" :loading="capabilities.loading" @click="loadCapabilities(true)">重新检测依赖</el-button>
    </div>
    <div v-if="plan" class="plan-note" aria-live="polite">
      <strong v-if="plan.unavailable">{{ plan.route.label }} · {{ plan.unavailable }}</strong>
      <strong v-else>将发送 {{ plan.acceptedCount }} 个文件到{{ plan.route.label }}</strong>
      <p>{{ plan.route.description }} 接收后不会自动执行。</p>
      <p v-if="plan.route.capability?.maximumAssets === 1">此操作一次接收一个文件，将替换当前源文件，保留其他参数。</p>
      <div v-else-if="workbookPair" class="workbook-pair">
        <strong>主表</strong><span>{{ outgoing[0].path }}</span> <strong>对照表</strong><span>{{ outgoing[1].path }}</span>
        <el-button size="small" :disabled="checking" @click="swapWorkbooks = !swapWorkbooks">交换主表和对照表</el-button>
      </div>
      <p v-if="plan.route.dependency && !plan.dependency && !plan.unavailable" class="muted">依赖状态尚未确认，目标工具会在运行前检查。</p>
    </div>
    <p v-else-if="explicitRoute && selection.length" role="status">当前文件与所选操作不匹配。请调整勾选或重新选择下一步。</p>
    <p v-else-if="capabilities.loading && selection.length" role="status">正在检测可用操作…</p>
    <el-empty v-else :image-size="48" :description="!selection.length ? '请选择要继续处理的文件' : routes.length ? '兼容操作暂不可用，请启用模块或检查依赖' : '没有兼容操作，可先只选择一个文件再试'" />
    <template #footer>
      <p v-if="plan?.skippedCount" class="skip-note" role="status">有 {{ plan.skippedCount }} 个结果会跳过，原因包括{{ skippedReasons }}。可重新选择操作或文件。</p>
      <span class="muted footer-note">文件留在本机，接收后仍需手动运行。</span>
      <el-button @click="opened = false">取消</el-button>
      <el-button type="primary" :disabled="checking || !!problem || !plan?.acceptedCount || !!plan?.unavailable" @click="send">交给下一工具</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
:global(.ppx-result-dialog) {
  display: flex;
  flex-direction: column;
  max-height: 92vh;
}
:global(.ppx-result-dialog .el-dialog__body) {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
}
:global(.ppx-result-dialog .el-dialog__header),
:global(.ppx-result-dialog .el-dialog__footer) {
  flex-shrink: 0;
}
.asset-filter {
  margin-top: 8px;
}
.asset-filter .el-input {
  width: min(250px, 100%);
}
.asset-filter .el-select {
  width: 130px;
}
.selection-tools,
.handoff-options,
.asset {
  display: flex;
  align-items: center;
  gap: 12px;
}
.selection-tools {
  flex-wrap: wrap;
  font-size: 13px;
}
.asset-list {
  display: block;
  line-height: 1.5;
  max-height: 30vh;
  overflow-y: auto;
  margin: 12px 0;
}
.asset {
  padding: 9px 0;
  border-bottom: 1px solid var(--ppx-glass-border);
}
.asset :deep(.el-checkbox) {
  max-width: 45%;
  min-width: 0;
}
.asset-name {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
}
.asset small {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ppx-text-muted);
}
.handoff-options {
  flex-wrap: wrap;
  margin-top: 20px;
}
.route-select {
  flex: 1;
  min-width: 200px;
}
.route-status {
  margin-left: 14px;
  color: var(--ppx-text-muted);
}
.plan-note {
  margin-top: 16px;
  padding: 16px;
  background: var(--ppx-bg-base);
  border-radius: var(--ppx-radius-md);
  line-height: 1.6;
}
.plan-note p {
  margin: 5px 0 0;
}
.workbook-pair {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr);
  gap: 6px 12px;
  margin-top: 10px;
  overflow-wrap: anywhere;
}
.workbook-pair .el-button {
  grid-column: 1 / -1;
  justify-self: start;
}
.skip-note {
  flex: 0 0 100%;
  margin: 0 0 8px;
  text-align: left;
  line-height: 1.5;
  overflow-wrap: anywhere;
  color: var(--el-color-warning-dark-2);
}
:global(.ppx-result-dialog .el-dialog__footer) {
  flex-wrap: wrap;
}
@media (max-height: 800px) {
  .asset-list {
    max-height: 20vh;
  }
  .handoff-options,
  .plan-note {
    margin-top: 8px;
  }
  .plan-note {
    padding: 10px;
  }
}
.muted {
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.footer-note {
  margin-right: auto;
}
@media (max-width: 640px) {
  .asset {
    flex-wrap: wrap;
  }
  .asset :deep(.el-checkbox) {
    max-width: 100%;
  }
  .asset small {
    flex-basis: 100%;
    order: 2;
  }
  .footer-note {
    display: block;
    margin-bottom: 8px;
  }
}
</style>
