<script setup>
import { computed, nextTick, onActivated, onMounted, reactive, ref, watch } from 'vue'
import { inputFieldsForSteps, manualField, withInputDefaults } from '@/utils/workflowInputs'
import { trackUnsavedChanges } from '@/composables/useExitNotice'
import { pendingWorkflowId, workspaceTool } from '@/utils/workspace'
import { ElMessage, ElMessageBox } from 'element-plus'
import { callApi, callApiRaw } from '@/utils/pyapi'
import { loadOperationCatalog, tasks } from '@/utils/taskCenter'
import OperationForm from '../shared/OperationForm.vue'
import ResultActions from '../shared/ResultActions.vue'
import WorkflowDataResult from './WorkflowDataResult.vue'
import { resultFieldsForStep } from '@/utils/workflowResults.mjs'
import { nextStepId, referencedSteps, renameStep, triggerLabel, validateOrder } from '@/utils/workflowSteps'

import { useInitialTab } from '@/composables/useInitialTab'
const props = defineProps({ initialTab: { type: String, default: '' } })

const activeTab = useInitialTab(['workflows', 'triggers', 'history'], () => props.initialTab, 'workflows', 'workflow')
const loading = ref(false)
const saving = ref(false)
const running = ref(false)
const checking = ref(false)
const preflightReport = ref(null)
const editorRoot = ref(null)
const editorBusy = computed(() => checking.value || saving.value || running.value || loading.value || bundleBusy.value)
let editorRevision = 0
const workflows = ref([])
const templates = ref([])
const methods = ref([])
const catalog = ref([])
const descriptor = (method) => catalog.value.find((item) => item.id === method)
const methodLabel = (method) => descriptor(method)?.label || method
const visibleFields = (method) => (descriptor(method)?.fields || []).filter((field) => !manualField(field))
const manualNote = (method) => {
  if (method === 'pdf_merge' || ((method.startsWith('pdf_') || method === 'ocr_pdf') && descriptor(method)?.fields.some(manualField))) {
    return '需要打开密码、加密或永久遮盖原文时，请在 PDF 工具中单独处理。工作流不保存这些内容。'
  }
  return descriptor(method)?.fields.some(manualField) ? '工作流不保存密码，需要密码的文件请在原工具中单独处理。' : ''
}
const inputFieldsFor = (steps) => inputFieldsForSteps(steps, descriptor)
const inputFields = computed(() => inputFieldsFor(editor.steps))
const workflowInputFields = (id) => inputFieldsFor(workflows.value.find((item) => item.id === id)?.steps)
const changeMethod = (step) => {
  step.argsText = JSON.stringify(
    Object.fromEntries(
      visibleFields(step.method)
        .filter((field) => field.default !== null && field.default !== undefined && field.default !== '')
        .map((field) => [field.name, field.initial ?? field.default])
    ),
    null,
    2
  )
}
const schedules = ref([])
const watches = ref([])
const runs = ref([])
const runTaskIds = ref({})
const selectedId = ref('')
const runInput = ref('{}')
const inputMode = ref('once')
const storedInput = ref({})
const inputForm = ref(null)
const argumentForms = new WeakMap()
const setArgumentForm = (step, form) => (form ? argumentForms.set(step, form) : argumentForms.delete(step))
const hasDefaults = computed(() => Object.keys(storedInput.value).length > 0)
const currentInputs = () => withInputDefaults(inputFields.value, parseObject(runInput.value, '运行输入'))
const runQuery = ref('')
const runStatus = ref('all')
const runTrigger = ref('all')
const runPage = ref(1)
const runLabels = { success: '成功', partial: '部分成功', failed: '失败', running: '运行中', canceled: '已取消', interrupted: '已中断' }
const triggerActionId = ref('')
const bundleBusy = ref(false)
const bundleOutput = ref('')
const historyBusy = ref(false)
const historyOutput = ref('')
const workflowQuery = ref('')
const filteredWorkflows = computed(() => {
  const keyword = workflowQuery.value.trim().toLowerCase()
  return workflows.value.filter((item) => !keyword || [item.name, item.description, ...(item.steps || []).map((step) => step.name)].join(' ').toLowerCase().includes(keyword))
})
const editor = reactive({ id: '', name: '', description: '', enabled: true, updatedAt: null, steps: [] })
const draftSignature = computed(() => JSON.stringify([editor, runInput.value, inputMode.value]))
const originalDraft = ref('')
const dirty = computed(() => Boolean(originalDraft.value) && originalDraft.value !== draftSignature.value)
trackUnsavedChanges(dirty)
const activeCount = computed(() => editor.steps.filter((step) => step.enabled !== false).length)
const canDiscard = async () => {
  if (!dirty.value) return true
  try {
    await ElMessageBox.confirm('当前工作流有未保存的修改，切换后将丢失这些修改。', '放弃本次修改？', { type: 'warning', confirmButtonText: '放弃并切换', cancelButtonText: '继续编辑' })
    return true
  } catch {
    return false
  }
}
const stepsWithResults = computed(() =>
  editor.steps.map((step, index) => ({
    id: step.id || `step-${index + 1}`,
    enabled: step.enabled !== false,
    name: step.name,
    resultFields: resultFieldsForStep(step, descriptor(step.method))
  }))
)
watch(
  [editor, runInput],
  () => {
    editorRevision += 1
    preflightReport.value = null
  },
  { deep: true, flush: 'sync' }
)
const draftSteps = () =>
  editor.steps.map((step, index) => ({
    id: step.id || `step-${index + 1}`,
    name: step.name || step.method,
    enabled: step.enabled !== false,
    method: step.method,
    args: parseStepArgs(step, index),
    onError: step.onError,
    onPartial: step.onPartial,
    retryCount: Number(step.retryCount || 0),
    retryDelaySeconds: Number(step.retryDelaySeconds || 0)
  }))
const checkConfiguration = async () => {
  if (checking.value) return false
  const revision = editorRevision
  checking.value = true
  preflightReport.value = null
  try {
    const response = await callApi('workflow_preflight', { steps: draftSteps(), input: currentInputs(), watch: {} })
    if (revision !== editorRevision) return false
    if (!response.ok || typeof response.data?.valid !== 'boolean') throw new Error(response.message || '配置检查失败，请重试')
    preflightReport.value = response.data
    return response.data.valid === true
  } catch (error) {
    if (revision === editorRevision) preflightReport.value = { valid: false, errors: [{ message: error?.message || '配置检查失败', index: error?.stepIndex, fieldPath: error?.stepIndex === undefined ? '/input' : '/' }], deferred: [] }
    return false
  } finally {
    checking.value = false
  }
}
const issueLabel = (issue) => (Number.isInteger(issue.index) ? `步骤 ${issue.index + 1} · ${editor.steps[issue.index]?.name || issue.stepId || ''}` : '运行配置')
const locateIssue = async (issue) => {
  let section = Number.isInteger(issue.index) ? editorRoot.value?.querySelector(`[data-step-index="${issue.index}"]`) : editorRoot.value?.querySelector('.run-input')
  let name = String(issue.fieldPath || '')
    .split('/')[1]
    ?.replaceAll('~1', '/')
    .replaceAll('~0', '~')
  try {
    const path = String(issue.fieldPath || '')
      .split('/')
      .slice(1)
      .map((key) => key.replaceAll('~1', '/').replaceAll('~0', '~'))
    const value = path.reduce((obj, key) => obj?.[key], JSON.parse(editor.steps[issue.index]?.argsText || '{}'))
    const source = typeof value === 'string' && /^\{\{\s*input\.([\p{L}\p{N}_-]+)(?:\.[\p{L}\p{N}_-]+)*\s*\}\}$/u.exec(value)
    if (source) {
      section = editorRoot.value?.querySelector('.run-input')
      name = source[1]
    }
  } catch {
    // Invalid JSON is located at its step so it can be repaired in place.
  }
  const form = section?.classList.contains('run-input') ? inputForm.value : argumentForms.get(editor.steps[issue.index])
  form?.reveal(name)
  await nextTick()
  const field = [...(section?.querySelectorAll('[data-field-name]') || [])].find((node) => node.dataset.fieldName === name)
  const target = field || section
  target?.scrollIntoView({ behavior: 'smooth', block: 'center' })
  target?.querySelector('input:not([disabled]), textarea:not([disabled]), button:not([disabled])')?.focus({ preventScroll: true })
}
const resumeCounts = (info) =>
  [
    ['processedInputCount', '本次处理', '项'],
    ['retainedInputCount', '沿用已完成输入', '项'],
    ['retainedOutputCount', '沿用输出', '个']
  ]
    .filter(([key]) => typeof info?.[key] === 'number' && Number.isFinite(info[key]))
    .map(([key, label, unit]) => `${label} ${info[key]} ${unit}`)
    .join(' / ')
const triggerDefaults = (kind) => ({
  id: '',
  expectedUpdatedAt: null,
  enabled: true,
  workflowId: workflows.value[0]?.id || '',
  name: '',
  input: '{}',
  ...(kind === 'schedule' ? { intervalMinutes: 60 } : { path: '', extensions: '', recursive: false, debounceSeconds: 3 })
})
const scheduleForm = reactive(triggerDefaults('schedule'))
const watchForm = reactive(triggerDefaults('watch'))
const triggerSaving = ref('')
const triggerRoot = ref(null)
const schedulerRunning = ref(false)

const workflowOptions = computed(() => workflows.value.map((item) => ({ value: item.id, label: item.name })))
const triggerRows = computed(() => [...schedules.value.map((item) => ({ ...item, kind: 'schedule' })), ...watches.value.map((item) => ({ ...item, kind: 'watch' }))])
const filteredRuns = computed(() => {
  const keyword = runQuery.value.trim().toLowerCase()
  return runs.value.filter((run) => {
    if (runStatus.value === 'attention') {
      if (!['failed', 'partial', 'canceled', 'interrupted'].includes(run.status)) return false
    } else if (runStatus.value !== 'all' && run.status !== runStatus.value) return false
    if (runTrigger.value !== 'all' && String(run.trigger || '').split(':')[0] !== runTrigger.value) return false
    if (!keyword) return true
    return [run.id, run.workflowName, run.workflowId, triggerLabel(run.trigger), run.trigger, ...(run.steps || []).flatMap((step) => [step.name, step.method, step.message])].join(' ').toLowerCase().includes(keyword)
  })
})
const pagedRuns = computed(() => filteredRuns.value.slice((runPage.value - 1) * 20, runPage.value * 20))
const runTaskId = (run) => runTaskIds.value[run.id] || tasks.value.find((task) => task.workflowRunId === run.id)?.id || ''
watch([runQuery, runStatus, runTrigger], () => {
  runPage.value = 1
})

const formatTime = (value) => {
  if (!value) return '—'
  return new Date(Number(value) * 1000).toLocaleString()
}

const parseObject = (text, label) => {
  let value
  try {
    value = JSON.parse(text || '{}')
  } catch {
    throw new Error(`${label}的 JSON 格式不完整，请修正后继续`)
  }
  if (!value || Array.isArray(value) || typeof value !== 'object') throw new Error(`${label}必须是 JSON 对象`)
  return value
}
const parseStepArgs = (step, index) => {
  try {
    return parseObject(step.argsText, `步骤 ${index + 1} 参数`)
  } catch (error) {
    error.stepIndex = index
    throw error
  }
}

const createStep = () => {
  const id = nextStepId(editor.steps)
  const method = methods.value.includes('image_batch_compress') ? 'image_batch_compress' : methods.value[0] || ''
  const step = { id, draftId: id, enabled: true, name: '步骤 ' + (editor.steps.length + 1), method, argsText: '{}', onError: 'stop', onPartial: 'continue', retryCount: 0, retryDelaySeconds: 1 }
  changeMethod(step)
  return step
}
const resetEditor = () => {
  selectedId.value = ''
  Object.assign(editor, { id: '', name: '新工作流', description: '', enabled: true, updatedAt: null, steps: [] })
  editor.steps.push(createStep())
  runInput.value = '{}'
  storedInput.value = {}
  inputMode.value = 'once'
  originalDraft.value = draftSignature.value
}

const loadEditor = (workflow, sessionInput) => {
  selectedId.value = workflow.id
  Object.assign(editor, {
    id: workflow.id,
    name: workflow.name || '',
    description: workflow.description || '',
    enabled: workflow.enabled !== false,
    updatedAt: workflow.updatedAt ?? null,
    steps: (workflow.steps || []).map((step) => ({
      ...step,
      draftId: step.id,
      enabled: step.enabled !== false,
      onPartial: step.onPartial || 'continue',
      retryCount: Number(step.retryCount || 0),
      retryDelaySeconds: Number(step.retryDelaySeconds || 0),
      argsText: JSON.stringify(step.args || {}, null, 2)
    }))
  })
  storedInput.value = workflow.inputExample || {}
  inputMode.value = 'once'
  runInput.value = sessionInput ?? JSON.stringify(storedInput.value, null, 2)
  originalDraft.value = draftSignature.value
}

const selectWorkflow = async (workflow) => {
  if (editorBusy.value || !(await canDiscard())) return
  if (workflow) loadEditor(workflow)
  else resetEditor()
}
const duplicateWorkflow = () => {
  selectedId.value = ''
  editor.id = ''
  editor.updatedAt = null
  editor.name = editor.name.slice(0, 115) + ' 副本'
  storedInput.value = {}
  inputMode.value = 'once'
  originalDraft.value = 'copy'
  ElMessage.info('已复制步骤，本次输入仍可使用。保存时将创建新工作流，不复制已保存的默认输入和触发器')
}
const openRunWorkflow = async (run) => {
  const workflow = workflows.value.find((item) => item.id === run.workflowId)
  if (!workflow) return ElMessage.warning('原工作流已删除，仍可查看运行记录')
  if (workflow.id !== editor.id) {
    if (!(await canDiscard())) return
    loadEditor(workflow)
  }
  activeTab.value = 'workflows'
}
const openLinkedTask = (id) => {
  if (id) window.dispatchEvent(new CustomEvent('ppx-navigate', { detail: { tool: 'tasks', feature: id } }))
}

const refresh = async (keepSelection = true) => {
  loading.value = true
  try {
    const [listResponse, templateResponse, methodResponse, operations] = await Promise.all([callApi('workflow_list'), callApi('workflow_templates'), callApi('workflow_methods'), loadOperationCatalog()])
    catalog.value = operations
    if (!listResponse.ok) throw new Error(listResponse.message || '读取工作流失败')
    workflows.value = listResponse.data.workflows || []
    schedules.value = listResponse.data.schedules || []
    watches.value = listResponse.data.watches || []
    runs.value = listResponse.data.runs || []
    runTaskIds.value = listResponse.data.runTaskIds || {}
    templates.value = templateResponse.ok ? templateResponse.data.templates || [] : []
    methods.value = methodResponse.ok ? methodResponse.data.methods || [] : []
    schedulerRunning.value = Boolean(listResponse.data.running)
    runPage.value = Math.max(1, Math.min(runPage.value, Math.ceil(filteredRuns.value.length / 20)))
    const selected = workflows.value.find((item) => item.id === selectedId.value)
    const requested = workspaceTool.value === 'workflow' && pendingWorkflowId.value
    if (requested) {
      pendingWorkflowId.value = ''
      const saved = workflows.value.find((item) => item.id === requested)
      activeTab.value = 'workflows'
      workflowQuery.value = ''
      if (saved && (await canDiscard())) loadEditor(saved)
      else if (!saved) ElMessage.warning('新保存的工作流已不在列表中，请刷新确认')
    } else if (!keepSelection) {
      if (workflows.value.length) loadEditor(workflows.value[0])
      else resetEditor()
    } else if (selectedId.value && (selectedId.value !== editor.id || !dirty.value)) {
      if (!selected) resetEditor()
      else if (selected.id !== editor.id || selected.updatedAt !== editor.updatedAt) loadEditor(selected)
    }
    for (const form of [scheduleForm, watchForm]) {
      if (!form.id && !workflows.value.some((item) => item.id === form.workflowId)) form.workflowId = workflows.value[0]?.id || ''
    }
  } catch (error) {
    ElMessage.error(error?.message || '加载自动化中心失败')
  } finally {
    loading.value = false
  }
}

const useTemplate = async (template) => {
  if (editorBusy.value || !(await canDiscard())) return
  saving.value = true
  try {
    const response = await callApi('workflow_create_from_template', { templateId: template.id })
    if (!response.ok) return ElMessage.error(response.message || '创建失败')
    ElMessage.success('已从模板创建，可继续调整参数')
    selectedId.value = response.data.workflow.id
    await refresh(true)
  } catch (error) {
    ElMessage.error(error?.message || '创建失败')
  } finally {
    saving.value = false
  }
}

const bindStepInput = (step, field) => {
  if (editorBusy.value) return
  try {
    const inputs = parseObject(runInput.value, '运行输入')
    const args = parseObject(step.argsText, '步骤参数')
    const used = new Set([...Object.keys(inputs), ...inputFields.value.map((item) => item.name)])
    let name = field.name
    let sequence = 2
    while (used.has(name)) name = field.name + '_' + sequence++
    const value = args[field.name] ?? field.default
    if (value != null) inputs[name] = value
    args[field.name] = '{{input.' + name + '}}'
    runInput.value = JSON.stringify(inputs, null, 2)
    step.argsText = JSON.stringify(args, null, 2)
    ElMessage.success('已将“' + field.label + '”移到本次运行输入，变量名为 ' + name)
  } catch (error) {
    ElMessage.warning(error.message)
  }
}
const addStep = () => editor.steps.push(createStep())
const duplicateStep = (index) => {
  const source = editor.steps[index]
  const id = nextStepId(editor.steps)
  editor.steps.splice(index + 1, 0, { ...source, id, draftId: id, name: (source.name || methodLabel(source.method)).slice(0, 115) + ' 副本' })
}
const commitStepId = (step) => {
  try {
    renameStep(editor.steps, step, step.draftId)
  } catch (error) {
    ElMessage.warning(error.message)
  } finally {
    step.draftId = step.id
  }
}
const changeOrder = (steps) => {
  try {
    validateOrder(steps)
    editor.steps = steps
  } catch (error) {
    ElMessage.warning(error.message)
  }
}
const moveStep = (index, offset) => {
  const next = index + offset
  if (next < 0 || next >= editor.steps.length) return
  const steps = [...editor.steps]
  steps.splice(next, 0, steps.splice(index, 1)[0])
  changeOrder(steps)
}
const toggleStep = (index) => {
  const steps = [...editor.steps]
  const step = steps[index]
  steps[index] = { ...step, enabled: step.enabled === false }
  changeOrder(steps)
}
const removeStep = (index) => {
  const step = editor.steps[index]
  try {
    const consumer = editor.steps.find((item) => item !== step && referencedSteps(item).has(step.id))
    if (consumer) return ElMessage.warning('请先修改“' + consumer.name + '”中对该步骤的引用')
    editor.steps.splice(index, 1)
  } catch (error) {
    ElMessage.warning(error.message)
  }
}

const saveWorkflow = async () => {
  if (!editor.name.trim()) return ElMessage.warning('请填写工作流名称')
  if (!editor.steps.length) return ElMessage.warning('至少添加一个步骤')
  let steps
  try {
    validateOrder(editor.steps)
    steps = draftSteps()
  } catch (error) {
    return ElMessage.error(error.message)
  }
  saving.value = true
  try {
    const sessionInput = runInput.value
    const input = currentInputs()
    const inputExample = inputMode.value === 'save' ? input : inputMode.value === 'clear' ? {} : storedInput.value
    const response = await callApi('workflow_save', {
      id: editor.id,
      expectedUpdatedAt: editor.updatedAt,
      validateArguments: true,
      name: editor.name,
      description: editor.description,
      enabled: editor.enabled,
      steps,
      inputExample
    })
    if (!response.ok) throw new Error(response.message || '保存失败')
    loadEditor(response.data.workflow, sessionInput)
    if (!running.value) ElMessage.success('工作流已保存')
    await refresh(true)
    return response.data.workflow
  } catch (error) {
    ElMessage.error(error?.message || '保存失败')
  } finally {
    saving.value = false
  }
}

const removeWorkflow = async () => {
  if (!editor.id || editorBusy.value) return
  saving.value = true
  try {
    await ElMessageBox.confirm('关联的定时任务和目录监听也会一并删除，是否继续？', '删除工作流', { type: 'warning' })
    const response = await callApi('workflow_delete', { id: editor.id })
    if (!response.ok) return ElMessage.error(response.message || '删除失败')
    ElMessage.success('已删除')
    await refresh(false)
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error?.message || '删除失败')
  } finally {
    saving.value = false
  }
}

const runWorkflow = async () => {
  if (editorBusy.value || !editor.enabled || !activeCount.value) return
  running.value = true
  try {
    if (!(await checkConfiguration())) return
    const input = currentInputs()
    const saved = await saveWorkflow()
    if (!saved?.id) return
    const response = await callApi('workflow_run', { id: saved.id, expectedUpdatedAt: saved.updatedAt, input })
    if (response.ok && response.data?.partial) ElMessage.warning('工作流部分完成，请查看步骤记录和已生成文件')
    else if (response.ok) ElMessage.success('工作流执行完成')
    else ElMessage.error(response.message || '工作流执行失败')
    await refresh(true)
    activeTab.value = 'history'
  } catch (error) {
    ElMessage.error(error?.message || '执行失败')
  } finally {
    running.value = false
  }
}

const exportBundle = async (scope = 'all') => {
  if (scope === 'selected' && !editor.id) return ElMessage.warning('请先选择一个工作流')
  if (dirty.value) return ElMessage.warning('请先保存当前工作流，或重新载入已保存版本后导出')
  bundleBusy.value = true
  try {
    const response = await callApi('workflow_bundle_export', scope === 'selected' ? { ids: [editor.id] } : {})
    if (!response.ok) return ElMessage.error(response.message || '导出失败')
    bundleOutput.value = response.data.output
    ElMessage.success(`已导出 ${response.data.workflowCount} 个工作流到下载目录`)
  } catch (error) {
    ElMessage.error(error?.message || '导出失败')
  } finally {
    bundleBusy.value = false
  }
}

const importBundle = async () => {
  if (!(await canDiscard())) return
  bundleBusy.value = true
  try {
    const files = await callApiRaw('system_pyCreateFileDialog', ['PPX 工作流包 (*.json)'], '', false)
    if (!files?.length) return
    const response = await callApi('workflow_bundle_import', { filePath: files[0].path })
    if (!response.ok) return ElMessage.error(response.message || '导入失败')
    const renamed = Number(response.data.renamedCount || 0)
    ElMessage.success(`已导入 ${response.data.importedCount} 个工作流${renamed ? `，${renamed} 个同名 ID 已安全重命名` : ''}`)
    selectedId.value = response.data.workflows?.[0]?.id || ''
    await refresh(true)
  } catch (error) {
    ElMessage.error(error?.message || '导入失败')
  } finally {
    bundleBusy.value = false
  }
}

const revealBundle = async () => {
  if (!bundleOutput.value) return
  const response = await callApi('system_revealFile', bundleOutput.value)
  if (!response.ok) ElMessage.error(response.message || '无法定位模板包')
}

const exportRuns = async (format) => {
  if (historyBusy.value || !filteredRuns.value.length) return
  const ids = filteredRuns.value.map((run) => run.id)
  historyBusy.value = true
  try {
    const outputDir = await callApiRaw('system_pySelectDirDialog', '')
    if (!outputDir) return
    const response = await callApi('workflow_runs_export', { format, ids, outputDir })
    if (!response.ok) throw new Error(response.message || '导出失败')
    historyOutput.value = response.data.output
    ElMessage.success('已导出 ' + response.data.runCount + ' 次运行，共 ' + response.data.rowCount + ' 条记录')
  } catch (error) {
    ElMessage.error(error?.message || '导出运行记录失败')
  } finally {
    historyBusy.value = false
  }
}

const clearRuns = async () => {
  const completed = filteredRuns.value.filter((run) => run.status !== 'running')
  const ids = completed.map((run) => run.id)
  const statuses = [...new Set(completed.map((run) => run.status))]
  if (!ids.length) return ElMessage.warning('当前筛选中没有已结束的运行记录')
  historyBusy.value = true
  try {
    const preview = await callApi('workflow_runs_clear', { ids, statuses, dryRun: true })
    if (!preview.ok) return ElMessage.error(preview.message || '无法生成清理预览')
    const count = Number(preview.data.removableCount || 0)
    if (!count) return ElMessage.warning('没有可清理的运行记录')
    const linked = Number(preview.data.linkedRunCount || 0)
    const impact = linked ? `另有 ${linked} 条保留的运行记录引用了本次清理的记录，缺失的步骤无法再续跑。` : ''
    await ElMessageBox.confirm(`将清除 ${count} 条已结束的运行记录。输出文件保留，清除后无法用这些记录续跑。${impact}`, '清理运行记录', { type: 'warning', confirmButtonText: '清理 ' + count + ' 条', cancelButtonText: '返回' })
    const response = await callApi('workflow_runs_clear', { ids: preview.data.removableIds, statuses })
    if (!response.ok) return ElMessage.error(response.message || '清理失败')
    ElMessage.success(response.message)
    await refresh(true)
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error?.message || '清理失败')
  } finally {
    historyBusy.value = false
  }
}

const resetTrigger = (kind) => {
  Object.assign(kind === 'schedule' ? scheduleForm : watchForm, triggerDefaults(kind))
}
const editTrigger = (trigger) => {
  const form = trigger.kind === 'schedule' ? scheduleForm : watchForm
  const fields = triggerDefaults(trigger.kind)
  for (const key of Object.keys(fields)) fields[key] = trigger[key] ?? fields[key]
  fields.input = JSON.stringify(trigger.input || {}, null, 2)
  fields.expectedUpdatedAt = trigger.updatedAt ?? null
  if (trigger.kind === 'watch') fields.extensions = (trigger.extensions || []).join(',')
  Object.assign(form, fields)
  triggerRoot.value?.scrollIntoView({ block: 'start', behavior: 'smooth' })
}

const changeTriggerWorkflow = async (form, id) => {
  if (id === form.workflowId || triggerSaving.value) return
  if (form.input.trim() && form.input.trim() !== '{}') {
    try {
      await ElMessageBox.confirm('更换工作流会清空当前触发器的运行输入，避免沿用其他流程的文件范围。', '更换工作流？', { confirmButtonText: '更换并清空', cancelButtonText: '保留当前设置' })
    } catch {
      return
    }
  }
  form.workflowId = id
  form.input = '{}'
}
const saveTrigger = async (kind) => {
  if (triggerSaving.value) return
  const form = kind === 'schedule' ? scheduleForm : watchForm
  if (!form.workflowId || (kind === 'watch' && !form.path.trim())) return ElMessage.warning('请先选择工作流并填写触发规则')
  triggerSaving.value = kind
  try {
    const input = withInputDefaults(workflowInputFields(form.workflowId), parseObject(form.input, '运行输入'))
    const response = await callApi('workflow_' + kind + '_save', { ...form, input, validateArguments: true })
    if (!response.ok) throw new Error(response.message || '保存失败')
    ElMessage.success(response.message + (form.enabled ? '，已启用' : '，当前停用'))
    resetTrigger(kind)
    await refresh(true)
  } catch (error) {
    ElMessage.error(error.message || '保存失败')
  } finally {
    triggerSaving.value = ''
  }
}

const selectWatchFolder = async () => {
  try {
    const path = await callApiRaw('system_pySelectDirDialog', watchForm.path || '')
    if (path) watchForm.path = path
  } catch (error) {
    ElMessage.error(error?.message || '选择目录失败')
  }
}

const removeTrigger = async (kind, id) => {
  const method = kind === 'schedule' ? 'workflow_schedule_delete' : 'workflow_watch_delete'
  try {
    const response = await callApi(method, { id })
    if (!response.ok) throw new Error(response.message || '删除失败')
    if ((kind === 'schedule' ? scheduleForm : watchForm).id === id) resetTrigger(kind)
    ElMessage.success('触发器已删除')
    await refresh(true)
  } catch (error) {
    ElMessage.error(error.message || '删除失败')
  }
}

const toggleTrigger = async (trigger, enabled) => {
  triggerActionId.value = trigger.id
  try {
    const response = await callApi('workflow_trigger_set_enabled', { kind: trigger.kind, id: trigger.id, enabled, validateArguments: true })
    if (!response.ok) {
      await refresh(true)
      return ElMessage.error(response.message || '更新触发器失败')
    }
    ElMessage.success(response.message)
    await refresh(true)
  } catch (error) {
    ElMessage.error(error?.message || '更新触发器失败')
    await refresh(true)
  } finally {
    triggerActionId.value = ''
  }
}

const runTriggerNow = async (trigger) => {
  triggerActionId.value = trigger.id
  try {
    let filePath
    if (trigger.kind === 'watch') {
      const files = await callApiRaw('system_pyCreateFileDialog', ['全部文件 (*.*)'], '', false)
      if (!files?.length) return
      if (files.length !== 1) return ElMessage.warning('请从监听目录中选择一个文件')
      filePath = files[0].path
    }
    const response = await callApi('workflow_trigger_run_now', { kind: trigger.kind, id: trigger.id, filePath })
    if (response.ok) ElMessage.success(response.message || '已提交运行')
    else ElMessage.error(response.message || '提交运行失败')
    await refresh(true)
  } catch (error) {
    ElMessage.error(error?.message || '提交运行失败')
  } finally {
    triggerActionId.value = ''
  }
}

onMounted(() => refresh(false))
onActivated(() => {
  if (pendingWorkflowId.value && !loading.value) refresh()
})
</script>

<template>
  <div v-loading="loading" class="workflow-tool">
    <el-tabs v-model="activeTab" class="workflow-tabs">
      <el-tab-pane label="工作流" name="workflows">
        <div class="workflow-grid">
          <aside class="workflow-list">
            <div class="section-head">
              <strong>我的工作流</strong>
              <el-button size="small" :disabled="editorBusy" @click="selectWorkflow()">新建</el-button>
            </div>
            <div class="bundle-toolbar">
              <el-button size="small" :disabled="editorBusy" :loading="bundleBusy" @click="importBundle">导入模板包</el-button>
              <el-dropdown :disabled="!workflows.length || editorBusy" @command="exportBundle">
                <el-button size="small" :loading="bundleBusy" :disabled="!workflows.length">导出模板包</el-button>
                <template #dropdown>
                  <el-dropdown-menu>
                    <el-dropdown-item command="selected" :disabled="!editor.id">当前工作流</el-dropdown-item>
                    <el-dropdown-item command="all">全部工作流</el-dropdown-item>
                  </el-dropdown-menu>
                </template>
              </el-dropdown>
            </div>
            <small class="bundle-hint">包含步骤参数与输入示例，不含运行历史；分享前请检查敏感字段。</small>
            <el-button v-if="bundleOutput" class="bundle-output" text type="primary" size="small" @click="revealBundle">定位最近导出的模板包</el-button>
            <el-input v-if="workflows.length > 3" v-model="workflowQuery" size="small" clearable placeholder="查找工作流或步骤" />
            <button v-for="item in filteredWorkflows" :key="item.id" class="workflow-list-item" :class="{ active: item.id === selectedId }" type="button" :disabled="editorBusy" @click="selectWorkflow(item)">
              <span>{{ item.name }}</span>
              <small>{{ item.steps?.length || 0 }} 步 · {{ item.enabled === false ? '停用' : '启用' }}</small>
            </button>
            <el-empty v-if="!filteredWorkflows.length" :image-size="54" :description="workflowQuery ? '没有匹配的工作流' : '还没有工作流'" />

            <div class="template-title">内置模板</div>
            <div v-for="template in templates" :key="template.id" class="template-card">
              <strong>{{ template.name }}</strong>
              <p>{{ template.description }}</p>
              <el-button size="small" plain :disabled="editorBusy" @click="useTemplate(template)">使用模板</el-button>
            </div>
          </aside>

          <section ref="editorRoot" class="workflow-editor">
            <div class="editor-top">
              <div>
                <h3>{{ editor.id ? '编辑工作流' : '新建工作流' }} <el-tag v-if="dirty" size="small" type="warning">未保存</el-tag></h3>
                <p>共 {{ editor.steps.length }} 步，启用 {{ activeCount }} 步。可引用前序结果，步骤 ID 改名时自动同步引用。</p>
              </div>
              <el-switch v-model="editor.enabled" active-text="启用" :disabled="editorBusy" />
            </div>
            <el-form label-position="top" :disabled="editorBusy">
              <div class="two-columns">
                <el-form-item label="名称">
                  <el-input v-model="editor.name" maxlength="120" />
                </el-form-item>
                <el-form-item label="说明">
                  <el-input v-model="editor.description" maxlength="500" />
                </el-form-item>
              </div>

              <section class="run-setup">
                <h4>本次运行</h4>
                <p>检查配置不会保存或执行。立即运行会先检查并保存当前步骤。运行输入会记入本机任务历史。</p>
                <el-form-item label="运行输入" class="run-input">
                  <OperationForm ref="inputForm" v-model="runInput" :fields="inputFields" :disabled="editorBusy" />
                </el-form-item>
                <el-form-item v-if="inputFields.length || hasDefaults || runInput.trim() !== '{}'" label="保存工作流时如何处理运行输入">
                  <el-radio-group v-model="inputMode" :disabled="editorBusy">
                    <el-radio label="once">{{ hasDefaults ? '仅本次使用，保留原默认值' : '仅本次使用' }}</el-radio>
                    <el-radio label="save">保存为下次默认值</el-radio>
                    <el-radio v-if="hasDefaults" label="clear">清除已保存的默认值</el-radio>
                  </el-radio-group>
                  <p v-if="inputMode === 'save'" class="step-note">填写的路径和内容会随工作流一起保存和导出。</p>
                </el-form-item>
                <div class="editor-actions">
                  <el-button v-if="editor.id" type="danger" plain @click="removeWorkflow">删除</el-button>
                  <span class="action-spacer" />
                  <el-button :loading="checking" @click="checkConfiguration">检查配置</el-button>
                  <el-button v-if="editor.id" @click="duplicateWorkflow">另存为副本</el-button>
                  <el-button :loading="saving" :disabled="editorBusy || !activeCount" @click="saveWorkflow">保存</el-button>
                  <el-button type="primary" :loading="running" :disabled="editorBusy || !editor.enabled || !activeCount" @click="runWorkflow">立即运行</el-button>
                </div>
                <div v-if="preflightReport" class="preflight-report" aria-live="polite" data-testid="preflight-report">
                  <strong>{{ preflightReport.valid ? '配置检查通过' : '配置尚未通过，请修正以下问题' }}</strong>
                  <ul v-if="preflightReport.errors?.length" class="preflight-issues">
                    <li v-for="(issue, index) in preflightReport.errors" :key="index">
                      <span>{{ issueLabel(issue) }} · {{ issue.fieldPath || '/' }}：{{ issue.message }}</span>
                      <el-button text type="primary" @click="locateIssue(issue)">定位</el-button>
                    </li>
                  </ul>
                  <p v-if="preflightReport.truncated">共 {{ preflightReport.errorCount }} 个问题，当前显示前 {{ preflightReport.errors.length }} 个；修正后请重新检查。</p>
                  <p v-if="preflightReport.deferred?.length">{{ preflightReport.deferred.length }} 处前序步骤输出将在执行后核对。</p>
                </div>
              </section>

              <div class="step-stack">
                <div v-for="(step, index) in editor.steps" :key="step.id" :data-step-index="index" class="step-card" :class="{ 'step-paused': !step.enabled }">
                  <div class="step-number">{{ index + 1 }}</div>
                  <div class="step-body">
                    <div class="step-row">
                      <el-input v-model="step.draftId" placeholder="步骤 ID" aria-label="步骤 ID" maxlength="80" @change="commitStepId(step)" />
                      <el-input v-model="step.name" placeholder="步骤名称" />
                      <el-select v-model="step.method" filterable placeholder="选择能力" @change="changeMethod(step)">
                        <el-option v-for="method in methods" :key="method" :label="methodLabel(method)" :value="method" />
                      </el-select>
                      <el-select v-model="step.onError" class="error-select">
                        <el-option label="失败即停止" value="stop" />
                        <el-option label="失败后继续" value="continue" />
                      </el-select>
                    </div>
                    <p v-if="!step.enabled" class="step-note">本步已停用，运行时跳过，参数仍会保留。</p>
                    <p v-if="manualNote(step.method)" class="step-note">{{ manualNote(step.method) }}</p>
                    <OperationForm :ref="(el) => setArgumentForm(step, el)" v-model="step.argsText" :fields="visibleFields(step.method)" :previous="stepsWithResults.slice(0, index).filter((item) => item.enabled)" :disabled="editorBusy" :step-input="step.enabled ? step.id : ''" @request-input="bindStepInput(step, $event)" />
                    <div class="step-policy">
                      <el-select v-model="step.onPartial" class="partial-select" aria-label="部分成功时的处理方式">
                        <el-option label="部分成功后继续" value="continue" />
                        <el-option label="部分成功即停止" value="stop" />
                      </el-select>
                      <span>失败自动重试</span>
                      <el-input-number :key="editorBusy ? 'locked-retry' : 'editable-retry'" v-model="step.retryCount" :disabled="editorBusy" :min="0" :max="5" size="small" />
                      <span>次，每次等待</span>
                      <el-input-number :key="editorBusy ? 'locked-delay' : 'editable-delay'" v-model="step.retryDelaySeconds" :disabled="editorBusy" :min="0" :max="300" size="small" />
                      <span>秒</span>
                    </div>
                  </div>
                  <div class="step-actions">
                    <el-button text type="primary" @click="duplicateStep(index)">复制</el-button>
                    <el-button text @click="toggleStep(index)">{{ step.enabled ? '停用' : '启用' }}</el-button>
                    <el-button text :disabled="index === 0" @click="moveStep(index, -1)">上移</el-button>
                    <el-button text :disabled="index === editor.steps.length - 1" @click="moveStep(index, 1)">下移</el-button>
                    <el-button text type="danger" :disabled="editor.steps.length < 2" @click="removeStep(index)">删除</el-button>
                  </div>
                </div>
              </div>
              <el-button plain class="add-step" @click="addStep">+ 添加步骤</el-button>
            </el-form>
          </section>
        </div>
      </el-tab-pane>

      <el-tab-pane label="触发器" name="triggers" :disabled="editorBusy">
        <div ref="triggerRoot" class="trigger-status">
          <span>{{ schedulerRunning ? '自动化服务运行中，仅在应用运行时触发。' : '自动化服务未运行，周期任务和目录监听暂不触发。' }}</span>
          <el-button size="small" :disabled="editorBusy" @click="refresh(true)">刷新状态</el-button>
        </div>
        <div class="trigger-grid">
          <el-card shadow="never">
            <template #header
              ><strong>{{ scheduleForm.id ? '编辑周期任务' : '周期运行' }}</strong></template
            >
            <el-form label-position="top" :disabled="Boolean(triggerSaving)">
              <el-form-item label="工作流">
                <el-select :model-value="scheduleForm.workflowId" filterable @change="changeTriggerWorkflow(scheduleForm, $event)"><el-option v-for="item in workflowOptions" :key="item.value" v-bind="item" /></el-select>
              </el-form-item>
              <div class="two-columns">
                <el-form-item label="名称"><el-input v-model="scheduleForm.name" placeholder="例如：每小时整理" /></el-form-item>
                <el-form-item label="间隔（分钟）"><el-input-number v-model="scheduleForm.intervalMinutes" :min="1" :max="525600" /></el-form-item>
              </div>
              <el-form-item label="运行输入"><OperationForm v-model="scheduleForm.input" :fields="workflowInputFields(scheduleForm.workflowId)" /></el-form-item>
              <el-switch v-model="scheduleForm.enabled" active-text="启用" />
              <el-button type="primary" :loading="triggerSaving === 'schedule'" @click="saveTrigger('schedule')">{{ scheduleForm.id ? '保存定时任务' : '创建定时任务' }}</el-button>
              <el-button v-if="scheduleForm.id" @click="resetTrigger('schedule')">取消编辑</el-button>
            </el-form>
          </el-card>

          <el-card shadow="never">
            <template #header
              ><strong>{{ watchForm.id ? '编辑目录监听' : '目录监听' }}</strong></template
            >
            <el-form label-position="top" :disabled="Boolean(triggerSaving)">
              <el-form-item label="工作流">
                <el-select :model-value="watchForm.workflowId" filterable @change="changeTriggerWorkflow(watchForm, $event)"><el-option v-for="item in workflowOptions" :key="item.value" v-bind="item" /></el-select>
              </el-form-item>
              <el-form-item label="监听目录">
                <el-input v-model="watchForm.path"
                  ><template #append><el-button @click="selectWatchFolder">选择</el-button></template></el-input
                >
              </el-form-item>
              <div class="two-columns">
                <el-form-item label="扩展名（逗号分隔）"><el-input v-model="watchForm.extensions" placeholder="pdf,png,jpg" /></el-form-item>
                <el-form-item label="稳定等待（秒）"><el-input-number v-model="watchForm.debounceSeconds" :min="1" :max="3600" /></el-form-item>
              </div>
              <el-form-item><el-checkbox v-model="watchForm.recursive">包含子目录</el-checkbox></el-form-item>
              <el-form-item label="附加输入"><OperationForm v-model="watchForm.input" :fields="workflowInputFields(watchForm.workflowId)" /></el-form-item>
              <p class="step-note">监听从启用后新增或变更的文件开始。运行输入中的 filePath 和 files 留空时，自动填入触发文件。</p>
              <el-switch v-model="watchForm.enabled" active-text="启用" />
              <el-button type="primary" :loading="triggerSaving === 'watch'" @click="saveTrigger('watch')">{{ watchForm.id ? '保存目录监听' : '创建目录监听' }}</el-button>
              <el-button v-if="watchForm.id" @click="resetTrigger('watch')">取消编辑</el-button>
            </el-form>
          </el-card>
        </div>

        <div class="trigger-list">
          <h3>触发器</h3>
          <el-table :data="triggerRows" empty-text="暂无触发器">
            <el-table-column label="类型" width="100"
              ><template #default="scope">{{ scope.row.kind === 'schedule' ? '周期' : '目录' }}</template></el-table-column
            >
            <el-table-column label="名称与关联工作流" min-width="155">
              <template #default="{ row }"
                ><b>{{ row.name }}</b>
                <div>{{ workflows.find((item) => item.id === row.workflowId)?.name || row.workflowId }}</div></template
              >
            </el-table-column>
            <el-table-column label="规则" min-width="240"
              ><template #default="scope">{{ scope.row.kind === 'schedule' ? `每 ${scope.row.intervalMinutes} 分钟` : scope.row.path }}</template></el-table-column
            >
            <el-table-column label="触发与提交情况" min-width="205">
              <template #default="{ row }">
                <div>最近 {{ formatTime(row.lastRunAt || row.lastEventAt) }}</div>
                <div v-if="row.kind === 'schedule' && row.enabled">下次 {{ formatTime(row.nextRunAt) }}</div>
                <small v-if="row.lastError" class="trigger-error">{{ row.lastError }}</small>
                <el-button v-else-if="row.lastTaskId" text size="small" type="primary" @click="openLinkedTask(row.lastTaskId)">查看最近任务</el-button>
              </template>
            </el-table-column>
            <el-table-column label="状态" width="100"
              ><template #default="scope"><el-switch :model-value="scope.row.enabled !== false" :loading="triggerActionId === scope.row.id" @change="toggleTrigger(scope.row, $event)" /></template
            ></el-table-column>
            <el-table-column label="操作" width="238" fixed="right">
              <template #default="scope">
                <el-button text :disabled="Boolean(triggerSaving)" @click="editTrigger(scope.row)">编辑</el-button>
                <el-button text type="primary" :loading="triggerActionId === scope.row.id" @click="runTriggerNow(scope.row)">{{ scope.row.kind === 'watch' ? '选文件运行' : '立即运行' }}</el-button>
                <el-popconfirm title="删除此触发器？工作流与历史记录将保留。" confirm-button-text="删除" cancel-button-text="取消" @confirm="removeTrigger(scope.row.kind, scope.row.id)">
                  <template #reference><el-button text type="danger">删除</el-button></template>
                </el-popconfirm>
              </template>
            </el-table-column>
          </el-table>
        </div>
      </el-tab-pane>

      <el-tab-pane label="运行记录" name="history" :disabled="editorBusy">
        <div class="history-head">
          <div>
            <h3>自动化运行记录</h3>
            <p>本机共 {{ runs.length }} 次运行，当前筛选 {{ filteredRuns.length }} 次。导出和清理覆盖筛选结果的全部页面。</p>
          </div>
          <div class="history-actions">
            <el-button v-if="historyOutput" text @click="callApiRaw('system_revealFile', historyOutput)">定位上次导出</el-button>
            <el-button :disabled="editorBusy || historyBusy" @click="refresh(true)">刷新</el-button>
            <el-dropdown :disabled="!filteredRuns.length || historyBusy" @command="exportRuns">
              <el-button :disabled="!filteredRuns.length || historyBusy">导出当前筛选</el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="json">JSON 完整记录</el-dropdown-item>
                  <el-dropdown-item command="csv">CSV 摘要</el-dropdown-item>
                  <el-dropdown-item command="csv-items">CSV 逐步明细</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
            <el-button type="danger" plain :loading="historyBusy" :disabled="editorBusy || !filteredRuns.length" @click="clearRuns">清理当前筛选</el-button>
          </div>
        </div>
        <div class="history-filters">
          <el-input v-model="runQuery" clearable placeholder="搜索工作流、步骤、异常信息或运行 ID" />
          <el-select v-model="runStatus">
            <el-option label="全部状态" value="all" />
            <el-option label="需要处理" value="attention" />
            <el-option label="成功" value="success" />
            <el-option label="部分成功" value="partial" />
            <el-option label="失败" value="failed" />
            <el-option label="已取消" value="canceled" />
            <el-option label="已中断" value="interrupted" />
            <el-option label="运行中" value="running" />
          </el-select>
          <el-select v-model="runTrigger">
            <el-option label="全部来源" value="all" />
            <el-option label="手动运行" value="manual" />
            <el-option label="周期任务" value="schedule" />
            <el-option label="目录监听" value="watch" />
          </el-select>
        </div>
        <el-collapse class="run-list">
          <el-collapse-item v-for="run in pagedRuns" :key="run.id" :name="run.id">
            <template #title>
              <div class="run-title">
                <el-tag :type="run.status === 'success' ? 'success' : ['running', 'partial'].includes(run.status) ? 'warning' : 'danger'" size="small">{{ runLabels[run.status] || run.status }}</el-tag>
                <strong>{{ run.workflowName || run.workflowId }}</strong>
                <span :title="run.trigger">{{ triggerLabel(run.trigger) }}</span>
                <time>{{ formatTime(run.startedAt) }}</time>
              </div>
            </template>
            <div class="run-links">
              <el-button text size="small" @click="openRunWorkflow(run)">查看当前工作流</el-button>
              <el-button v-if="runTaskId(run)" text type="primary" size="small" @click="openLinkedTask(runTaskId(run))">打开关联任务</el-button>
              <code>{{ run.id }}</code>
            </div>
            <p v-if="run.resumeOfRunId" class="resume-info">
              续跑来源：<code>{{ run.resumeOfRunId }}</code>
            </p>
            <el-timeline>
              <el-timeline-item v-for="step in run.steps || []" :key="step.id" :type="{ success: 'success', partial: 'warning', skipped: 'info' }[step.status] || 'danger'" :timestamp="formatTime(step.endedAt)">
                <strong>{{ step.name }}</strong> · <code>{{ step.method }}</code>
                <p>{{ step.message || (step.status === 'success' ? '完成' : '失败') }}</p>
                <p v-if="step.resumeInfo" class="resume-info">
                  <span v-if="step.resumeInfo.reusedStep">沿用已完成步骤，本次未重新执行。 </span><span v-if="step.resumeInfo.reason">{{ step.resumeInfo.reason }}。 </span>{{ resumeCounts(step.resumeInfo) }}
                </p>
                <WorkflowDataResult :result="step.result || {}" :fields="descriptor(step.method)?.resultFields || []" />
                <ResultActions v-if="step.result?.outputAssets?.length" :assets="step.result.outputAssets" :source-task-id="runTaskId(run)" />
                <small v-if="step.attemptCount > 1">共执行 {{ step.attemptCount }} 次（自动重试 {{ step.attemptCount - 1 }} 次）</small>
                <ul v-if="step.attempts?.length > 1" class="attempt-list">
                  <li v-for="attempt in step.attempts" :key="attempt.attempt">
                    <el-tag :type="attempt.status === 'success' ? 'success' : 'danger'" size="small" effect="plain">第 {{ attempt.attempt }} 次</el-tag>
                    <span>{{ attempt.message || (attempt.status === 'success' ? '完成' : '失败') }}</span>
                  </li>
                </ul>
              </el-timeline-item>
            </el-timeline>
          </el-collapse-item>
        </el-collapse>
        <el-empty v-if="!filteredRuns.length" :description="runs.length ? '没有符合筛选条件的运行记录' : '还没有运行记录'" />
        <el-pagination v-model:current-page="runPage" :page-size="20" :total="filteredRuns.length" layout="total, prev, pager, next" />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.trigger-status,
.run-links {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
  font-size: 12px;
  color: var(--ppx-text-secondary);
}
.trigger-error {
  display: block;
  color: var(--el-color-danger);
  overflow-wrap: anywhere;
}
.step-card.step-paused {
  border-style: dashed;
}
.step-paused .step-number {
  background: var(--ppx-text-muted);
}
.step-note {
  font-size: 12px;
  color: var(--ppx-text-muted);
  line-height: 1.65;
}
.step-actions .el-button + .el-button,
.editor-actions .el-button + .el-button,
.history-actions .el-button + .el-button,
.bundle-toolbar .el-button + .el-button {
  margin-left: 0;
}
.preflight-report {
  margin-top: 14px;
  padding: 12px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 8px;
  background: var(--ppx-bg-base);
  font-size: 12px;
}
.preflight-issues {
  max-height: 250px;
  overflow: auto;
  margin: 8px 0;
  padding: 0;
  list-style: none;
}
.preflight-issues li {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  overflow-wrap: anywhere;
}
.preflight-issues li span {
  min-width: 0;
}
.preflight-report p {
  margin: 8px 0 0;
}
.resume-info {
  overflow-wrap: anywhere;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.workflow-tool {
  container: workflow / inline-size;
  height: 100%;
  overflow: auto;
  padding: 18px clamp(10px, 2vw, 22px) 30px;
  box-sizing: border-box;
}
.workflow-tabs {
  min-height: 100%;
}
.workflow-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 18px;
}
.workflow-list,
.workflow-editor,
.trigger-list {
  border: 1px solid var(--ppx-glass-border);
  border-radius: 14px;
  background: var(--ppx-bg-elevated);
}
.workflow-list {
  min-width: 0;
  padding: 14px;
  align-self: start;
}
.section-head,
.editor-top,
.editor-actions,
.history-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}
.editor-actions {
  flex-wrap: wrap;
  gap: 8px;
}
.bundle-toolbar,
.history-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}
.bundle-toolbar {
  margin: 9px 0 4px;
}
.bundle-output {
  max-width: 100%;
  margin-bottom: 4px;
}
.bundle-hint {
  display: block;
  color: var(--ppx-text-muted);
  font-size: 10px;
  line-height: 1.5;
}
.workflow-list-item {
  overflow-wrap: anywhere;
  width: 100%;
  border: 1px solid transparent;
  border-radius: 9px;
  background: transparent;
  color: var(--ppx-text-primary);
  padding: 10px;
  margin-top: 6px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.workflow-list-item:hover,
.workflow-list-item.active {
  background: var(--ppx-bg-base);
  border-color: var(--accent);
}
.workflow-list-item small,
.template-card p,
.editor-top p,
.history-head p {
  color: var(--ppx-text-muted);
  margin: 0;
}
.template-title {
  margin: 20px 0 8px;
  font-size: 12px;
  color: var(--ppx-text-muted);
}
.template-card {
  border-top: 1px solid var(--ppx-glass-border);
  padding: 12px 4px;
}
.template-card p {
  font-size: 12px;
  line-height: 1.6;
  margin: 5px 0 9px;
}
.workflow-editor {
  container: workflow-editor / inline-size;
  padding: 18px;
  min-width: 0;
}
.editor-top {
  margin-bottom: 16px;
}
h3 {
  margin: 0 0 5px;
  font-size: 16px;
}
.editor-top p,
.history-head p {
  font-size: 12px;
}
.two-columns {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 190px), 1fr));
  gap: 14px;
}
.step-stack {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.step-card {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 10px;
  padding: 10px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 12px;
  background: var(--ppx-bg-base);
}
.step-number {
  width: 28px;
  height: 28px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: white;
  background: var(--accent);
  font-weight: 700;
}
.step-body {
  min-width: 0;
}
.step-row {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 8px;
  margin-bottom: 9px;
}
.step-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px;
}
.step-policy {
  margin-top: 9px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.step-policy .el-input-number {
  width: 96px;
}
.add-step {
  width: 100%;
  margin: 12px 0 16px;
}
.run-input {
  margin-top: 4px;
}
.run-setup {
  border-top: 1px solid var(--ppx-glass-border);
  border-bottom: 1px solid var(--ppx-glass-border);
  padding: 18px 0;
  margin-bottom: 20px;
}
.run-setup h4 {
  margin: 0 0 6px;
  font-size: 15px;
}
.run-setup p {
  color: var(--ppx-text-muted);
  font-size: 12px;
  line-height: 1.6;
  margin: 0 0 14px;
}
.partial-select {
  width: 180px;
}
.workflow-list-item:disabled {
  cursor: default;
  opacity: 0.6;
}
.action-spacer {
  flex: 1;
}
.trigger-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 425px), 1fr));
  gap: 18px;
}
.trigger-list {
  margin-top: 18px;
  padding: 18px;
}
.history-head {
  margin-bottom: 14px;
}
.history-filters {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 14px;
}
.history-filters .el-input {
  grid-column: 1 / -1;
}
.run-list {
  border-top: 1px solid var(--ppx-glass-border);
  overflow-wrap: anywhere;
}
.run-list :deep(.el-collapse-item__title) {
  min-width: 0;
}
.run-title {
  width: 100%;
  box-sizing: border-box;
  display: grid;
  grid-template-columns: minmax(90px, 0.65fr) minmax(0, 1fr);
  gap: 4px 10px;
  align-items: center;
  line-height: 1.5;
  padding: 8px 12px 8px 0;
}
.run-title .el-tag {
  justify-self: start;
}
.run-title span,
.run-title time {
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.attempt-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
  margin: 8px 0 0;
  padding: 0;
  list-style: none;
}
.attempt-list li {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
code {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: var(--accent);
}
/* The sidebar can change width without a viewport resize. Lay out the list
   against the workspace and each step against the remaining editor width. */
@container workflow (min-width: 820px) {
  .workflow-grid {
    grid-template-columns: clamp(226px, 26%, 270px) minmax(0, 1fr);
  }
}
@container workflow (min-width: 720px) {
  .history-filters {
    grid-template-columns: minmax(0, 1fr) 150px 150px;
  }
  .history-filters .el-input {
    grid-column: auto;
  }
  .run-title {
    grid-template-columns: 72px minmax(0, 1fr) 140px 174px;
  }
}
@container workflow (max-width: 820px) {
  .history-head {
    align-items: flex-start;
    flex-direction: column;
  }
  .workflow-tabs :deep(.el-pagination) {
    flex-wrap: wrap;
    row-gap: 8px;
  }
}
@container workflow (max-width: 540px) {
  .workflow-tabs :deep(.el-tabs__content) {
    padding: 12px 0;
  }
  .workflow-editor,
  .trigger-list {
    padding: 12px;
  }
}
@container workflow-editor (min-width: 460px) {
  .step-card {
    grid-template-columns: 30px minmax(0, 1fr);
    padding: 14px;
  }
  .step-row {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .step-actions {
    grid-column: 2;
  }
}
@container workflow-editor (min-width: 660px) {
  .step-card {
    grid-template-columns: 34px minmax(0, 1fr) 58px;
  }
  .step-row {
    grid-template-columns: minmax(86px, 0.75fr) minmax(105px, 1fr) minmax(150px, 1.4fr) 125px;
  }
  .step-actions {
    grid-column: 3;
    flex-direction: column;
    flex-wrap: nowrap;
    align-items: flex-end;
  }
}
@container workflow-editor (max-width: 550px) {
  .editor-actions {
    justify-content: flex-start;
  }
  .action-spacer {
    display: none;
  }
  .workflow-editor :deep(.field-value > .el-input),
  .workflow-editor :deep(.field-value > .el-textarea) {
    flex-basis: 100%;
  }
}
</style>
