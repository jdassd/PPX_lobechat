<!-- gui/src/components/webauto/WebAutoTool.vue
     网页自动化采集 —— 引导式（小白友好）界面。
     通过顶部步骤条带用户走完：环境准备 → 点选内容 → 配置字段 → 导出设置 → 运行结果。
     全部后端调用走 @/utils/pyapi 封装；所有定时器在 onUnmounted 清理。 -->
<script setup>
import { pendingWebResult, useDraft } from '../../utils/workspace'
import WebResultPanel from './WebResultPanel.vue'
import { reactive, ref, computed, onUnmounted, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { Monitor, Pointer, Setting, Download, VideoPlay, CircleClose, Files, Loading, CircleCheck } from '@element-plus/icons-vue'
import { callApi as pyCall, callApiRaw, callObservedTaskApi, hasPyApi } from '@/utils/pyapi'
import { tasks } from '@/utils/taskCenter'

/* ============================================================
 * 步骤定义
 * ============================================================ */
const STEP = {
  ENV: 0, // 环境准备
  PICK: 1, // 选择网页内容
  FIELDS: 2, // 配置字段与翻页
  RUN: 3, // 正式采集
  EXPORT: 4 // 检查和导出
}
const activeStep = ref(STEP.ENV)
const sample = ref(null)
const sampleError = ref('')
const sampling = ref(false)
const usableSample = (data) => !data?.partial && data?.success !== false && Array.isArray(data?.rows) && data.rows.some((row) => Object.values(row || {}).some((value) => String(value ?? '').trim()))
const sampleAccepted = computed(() => !sampling.value && !sampleError.value && Boolean(sample.value?.sampleRevision) && usableSample(sample.value))
let sampleRevision = 0
const validateSample = async () => {
  if (sampling.value) return
  if (fieldError.value) return ElMessage.warning(fieldError.value)
  const revision = ++sampleRevision
  sampling.value = true
  sample.value = null
  sampleError.value = ''
  try {
    const response = await pyCall('webauto_collect_preview', buildCollectOptions())
    if (revision !== sampleRevision) return
    if (!response.ok || response.data?.partial || response.data?.success === false) {
      sampleError.value = response.data?.error || response.message || '读取样本失败，请检查网页和采集配置后重试'
      return
    }
    if (!usableSample(response.data)) {
      sampleError.value = '样本中没有有效内容，请确认列表已加载并重新检查点选字段。'
      return
    }
    sample.value = response.data
    ElMessage.success('已读取 ' + response.data.rows.length + ' 行样本，请核对字段')
  } catch (error) {
    if (revision === sampleRevision) sampleError.value = error?.message || '读取样本失败，请检查网页和采集配置后重试'
  } finally {
    sampling.value = false
  }
}

/* ============================================================
 * 字段类型下拉（面向小白：把 href/src 翻译成人话）
 * ============================================================ */
const ATTR_OPTIONS = [
  { value: '', label: '文本内容' },
  { value: 'href', label: '链接地址' },
  { value: 'src', label: '图片地址' }
]
const attrLabel = (attr) => ATTR_OPTIONS.find((o) => o.value === (attr || ''))?.label || '文本内容'

/* ============================================================
 * 通用：桌面环境校验
 * ============================================================ */
const ensurePyReady = () => {
  if (!hasPyApi()) {
    ElMessage.warning('该功能需在桌面客户端中使用')
    return false
  }
  return true
}

/* ============================================================
 * 定时器集中管理（便于统一清理）
 * ============================================================ */
const timers = reactive({ install: null, pick: null, run: null })
const clearTimer = (key) => {
  if (timers[key]) {
    clearInterval(timers[key])
    timers[key] = null
  }
}
const clearAllTimers = () => {
  Object.keys(timers).forEach(clearTimer)
}
let sessionRevision = 0
onUnmounted(() => {
  sessionRevision++
  sampleRevision++
  clearAllTimers()
  if (hasPyApi() && (pick.active || pick.starting)) pyCall('webauto_pick_cancel').catch(() => {})
})

/* ============================================================
 * 步骤 0 —— 环境准备
 * ============================================================ */
const env = reactive({
  loading: false, // 首次检测中
  checked: false, // 是否已完成首次检测
  checkError: '', // 环境接口不可用时保留诊断信息
  installed: false, // 浏览器内核是否已就绪
  ready: false, // playwright 依赖是否已安装
  installing: false, // 是否正在下载
  progress: 0, // 下载进度 0-100，-1=不确定
  installError: '', // 下载错误
  sources: [], // 后端返回的下载源列表
  source: 'npmmirror', // 当前选中的下载源 id（默认国内镜像）
  customHost: '' // 自定义下载地址
})

// 下载源兜底列表（与后端保持一致；后端不可用时使用）
const FALLBACK_SOURCES = [
  { id: 'npmmirror', name: '国内镜像 · npmmirror（淘宝，推荐国内用户）', host: 'https://cdn.npmmirror.com/binaries/playwright', region: 'cn' },
  { id: 'default', name: '官方默认（海外节点，自动选择）', host: '', region: 'global' },
  { id: 'azure', name: '海外官方 · Azure CDN', host: 'https://playwright.azureedge.net', region: 'global' },
  { id: 'akamai', name: '海外官方 · Akamai 节点', host: 'https://playwright-akamai.azureedge.net', region: 'global' },
  { id: 'verizon', name: '海外官方 · Verizon 节点', host: 'https://playwright-verizon.azureedge.net', region: 'global' }
]
// 自定义来源（始终追加在末尾，让用户可手填任意镜像）
const CUSTOM_SOURCE = { id: 'custom', name: '自定义地址…', host: '', region: 'custom' }

// 下拉可选项 = 后端源（或兜底）+ 自定义
const displaySources = computed(() => {
  const base = env.sources.length ? env.sources : FALLBACK_SOURCES
  return [...base, CUSTOM_SOURCE]
})

// 解析当前选中的实际下载地址（空串=官方默认）
const resolvedHost = computed(() => {
  if (env.source === 'custom') return env.customHost.trim()
  const s = displaySources.value.find((x) => x.id === env.source)
  return s ? s.host || '' : ''
})

// 拉取后端下载源列表（失败则用前端兜底）
const loadSources = async () => {
  try {
    const { ok, data } = await pyCall('webauto_download_sources')
    if (ok && data && Array.isArray(data.sources) && data.sources.length) {
      env.sources = data.sources
      // 当前选中项不在列表中时回退到第一项
      if (env.source !== 'custom' && !data.sources.some((s) => s.id === env.source)) {
        env.source = data.sources[0].id
      }
    }
  } catch (e) {
    /* 忽略：使用前端兜底列表 */
  }
}

// 检测后端状态
const checkEnv = async () => {
  env.loading = true
  env.checkError = ''
  env.checked = false
  try {
    await loadSources()
    const { ok, data, message } = await pyCall('webauto_status')
    if (ok && data) {
      env.installed = !!data.installed
      env.ready = !!data.ready
      env.checked = true
    } else if (!ok) {
      env.checkError = message || '环境检测失败，请稍后重试'
    } else {
      env.checkError = '环境检测没有返回有效状态，请稍后重试'
    }
  } catch (e) {
    env.checkError = e?.message || '环境检测失败，请确认桌面客户端后重试'
  } finally {
    env.loading = false
    // 已就绪则直接进入下一步
    if (activeStep.value === STEP.ENV && env.checked && env.installed) activeStep.value = STEP.PICK
  }
}

// 开始下载浏览器内核
const startInstall = async () => {
  if (!ensurePyReady()) return
  if (env.source === 'custom' && !env.customHost.trim()) {
    ElMessage.warning('请填写自定义下载地址')
    return
  }
  env.installError = ''
  env.installing = true
  env.progress = -1
  try {
    const { ok, message } = await pyCall('webauto_install_browser', {
      host: resolvedHost.value,
      source: env.source
    })
    if (!ok) {
      env.installing = false
      ElMessage.error(message || '无法开始下载')
      return
    }
    pollInstall()
  } catch (e) {
    env.installing = false
    ElMessage.error(e?.message || '无法开始下载')
  }
}

// 轮询下载进度
const pollInstall = () => {
  clearTimer('install')
  timers.install = setInterval(async () => {
    try {
      const { ok, data } = await pyCall('webauto_install_status')
      if (!ok || !data) return
      env.installing = !!data.installing
      env.progress = typeof data.progress === 'number' ? data.progress : -1
      if (data.error) env.installError = data.error
      if (data.done) {
        clearTimer('install')
        env.installing = false
        if (data.success) {
          env.installed = true
          ElMessage.success('浏览器内核已就绪')
          activeStep.value = STEP.PICK
        } else {
          env.installError = data.error || '下载失败，请重试'
        }
      }
    } catch (e) {
      clearTimer('install')
      env.installing = false
      env.installError = e?.message || '下载过程中断'
    }
  }, 1000)
}

const installProgressText = computed(() => {
  if (env.progress < 0) return '正在下载，请耐心等待（无法预估剩余时间）…'
  return `已完成 ${env.progress}%`
})

/* ============================================================
 * 步骤 1 —— 点选网页内容
 * ============================================================ */
const pick = reactive({
  url: '',
  starting: false, // 点击“打开浏览器”后的过渡态
  active: false, // 点选会话是否进行中
  state: null, // webauto_pick_state 的原始 data
  finishing: false,
  closing: false,
  startError: '',
  pollFailures: 0
})

// 命中数量（容器/重复块）
const containerCount = computed(() => Number(pick.state?.containerCount) || 0)
const pickFields = computed(() => pick.state?.fields || [])
const hasPagination = computed(() => !!pick.state?.pagination)
const pickDetailActive = computed(() => !!pick.state?.detailActive)
const pickDetailFields = computed(() => pick.state?.detailFields || [])
const pickErrorSummary = computed(() => {
  const message = String(pick.startError || '')
  if (message.includes('关闭') || message.includes('已有')) return message
  if (/executable doesn't exist|browser.*(missing|not found)|chromium.*(missing|not found)/i.test(message)) {
    return '浏览器内核文件缺失或不可用，请重新检测环境并按提示下载。'
  }
  return '浏览器点选启动失败，请重新检测浏览器内核后重试。'
})

// 打开浏览器开始点选
const startPick = async () => {
  if (!ensurePyReady() || pick.active || pick.starting || pick.closing) return
  const revision = ++sessionRevision
  if (!pick.url.trim()) {
    ElMessage.warning('请先填写要采集的网址')
    return
  }
  pick.starting = true
  pick.startError = ''
  pick.pollFailures = 0
  try {
    const { ok, message } = await pyCall('webauto_pick_start', { url: pick.url.trim() })
    if (revision !== sessionRevision) {
      if (ok) pyCall('webauto_pick_cancel').catch(() => {})
      return
    }
    if (!ok) {
      pick.startError = message || '浏览器启动失败，请检查环境后重试'
      return
    }
    pick.active = true
    pick.state = null
    pollPick()
  } catch (e) {
    pick.startError = e?.message || '浏览器启动请求失败，请检查连接后重试'
  } finally {
    pick.starting = false
  }
}

// 轮询点选状态
const pollPick = () => {
  clearTimer('pick')
  const revision = sessionRevision
  let waiting = false
  timers.pick = setInterval(async () => {
    if (waiting || revision !== sessionRevision || pick.finishing) return
    waiting = true
    try {
      const { ok, data } = await pyCall('webauto_pick_state')
      if (revision !== sessionRevision || pick.finishing || pick.closing) return
      if (!ok || !data) {
        pick.pollFailures += 1
        if (pick.pollFailures >= 3) {
          clearTimer('pick')
          pick.startError = '无法读取浏览器点选状态，请检查桌面客户端连接后重试。'
          pick.active = false
        }
        return
      }
      pick.pollFailures = 0
      pick.state = data
      if (data.error) {
        pick.startError = data.error
        clearTimer('pick')
        pick.active = false
        return
      }
      // 用户在浏览器里点了“完成” → 自动收尾
      if (data.done && data.active) {
        clearTimer('pick')
        await finishPick()
      }
      if (data.active === false) {
        clearTimer('pick')
        pick.active = false
        pick.startError = '点选浏览器已关闭，请重新打开后再试。'
      }
    } catch (e) {
      if (revision !== sessionRevision) return
      pick.pollFailures += 1
      if (pick.pollFailures >= 3) {
        clearTimer('pick')
        pick.active = false
        pick.startError = e?.message || '无法读取浏览器点选状态，请检查桌面客户端连接后重试。'
      }
    } finally {
      waiting = false
    }
  }, 800)
}

// 完成选取 → 拉取 config
const finishPick = async () => {
  if (!ensurePyReady()) return
  if (pick.finishing || pick.closing || !pick.active) return
  const revision = ++sessionRevision
  pick.finishing = true
  clearTimer('pick')
  try {
    const { ok, data, message } = await pyCall('webauto_pick_finish')
    if (revision !== sessionRevision) return
    if (!ok || !data?.config) {
      ElMessage.error(message || '完成选取失败，请重试')
      return
    }
    applyConfig(data.config)
    // 浏览器会话保持打开：采集将在这个已通过 CF/登录的同一浏览器里就地进行
    pick.active = true
    ElMessage.success('已记住你选择的内容，浏览器先别关')
    activeStep.value = STEP.FIELDS
  } catch (e) {
    ElMessage.error(e?.message || '完成选取失败')
  } finally {
    pick.finishing = false
  }
}

// 只在后台已释放原窗口后允许继续。过期的轮询不能覆盖新会话。
const cancelPick = async () => {
  if (pick.closing || pick.starting || !ensurePyReady()) return false
  clearTimer('pick')
  const revision = ++sessionRevision
  pick.closing = true
  pick.startError = ''
  sampleRevision++
  sample.value = null
  try {
    let state = await pyCall('webauto_pick_cancel')
    while (state.ok && state.data?.closing) {
      await new Promise((resolve) => setTimeout(resolve, 500))
      if (revision !== sessionRevision) return false
      state = await pyCall('webauto_pick_state')
    }
    if (revision !== sessionRevision) return false
    if (!state.ok || state.data?.active) throw new Error(state.message || '点选窗口尚未关闭，请重试')
    pick.active = false
    pick.state = null
    return true
  } catch (error) {
    pick.startError = error?.message || '关闭点选窗口失败，请重试'
    ElMessage.error(pick.startError)
    return false
  } finally {
    pick.closing = false
  }
}

const retryPick = async () => {
  if (await cancelPick()) await startPick()
}

const recoverPickEnvironment = async () => {
  if (!(await cancelPick())) return
  activeStep.value = STEP.ENV
  await checkEnv()
}

/* ============================================================
 * 步骤 2 —— 配置字段与翻页（本地可编辑的配置中心）
 * ============================================================ */
const config = useDraft('webauto/WebAutoTool/config', {
  url: '',
  container: '',
  fields: [], // [{name, selector, attr}]
  pagination: { enabled: false, selector: '', maxPages: 5, waitMs: 800 },
  detail: { enabled: false, linkField: '', fields: [] }, // detail.fields: [{id, name, selector, attr}]
  limit: 0
})

// 把后端 pick_finish 的 config 灌进本地状态
watch(
  config,
  () => {
    sampleRevision++
    sample.value = null
    sampleError.value = ''
  },
  { deep: true, flush: 'sync' }
)
const applyConfig = (cfg) => {
  config.url = cfg.url || pick.url || ''
  config.container = cfg.container || ''
  config.fields = (cfg.fields || []).map((f) => ({
    id: f.id || '',
    name: f.name || '',
    selector: f.selector || '',
    attr: f.attr || ''
  }))
  const pg = typeof cfg.pagination === 'string' ? { enabled: !!cfg.pagination, selector: cfg.pagination } : cfg.pagination || {}
  config.pagination = {
    enabled: !!pg.enabled,
    selector: pg.selector || '',
    maxPages: pg.maxPages || 5,
    waitMs: pg.waitMs ?? 800
  }
  config.detail = {
    enabled: !!cfg.detailEnabled,
    linkField: cfg.detailLinkField || '',
    fields: (cfg.detailFields || []).map((f) => ({
      id: f.id || '',
      name: f.name || '',
      selector: f.selector || '',
      attr: f.attr || ''
    }))
  }
}

const removeField = (idx) => {
  config.fields.splice(idx, 1)
}
const removeDetailField = (idx) => {
  config.detail.fields.splice(idx, 1)
}

// 详情页“用哪个链接字段进入” —— 只取链接类字段
const linkFieldOptions = computed(() =>
  config.fields
    .filter((f) => f.attr === 'href')
    .map((f) => f.name.trim())
    .filter(Boolean)
)
// 链接列更名时保留用户已选的详情入口。
watch(
  () => config.fields.map(({ id, name, attr }) => ({ id, name: name.trim(), attr })),
  (next, previous) => {
    const source = previous.find((item) => item.attr === 'href' && item.name === config.detail.linkField)
    if (!source?.id) return
    const renamed = next.find((item) => item.id === source.id && item.attr === 'href')
    config.detail.linkField = renamed?.name || ''
  }
)

// 校验字段配置
// 注意：列表块（container）是可选的——后端无容器时会把整页当作 1 条记录采集，
// 点选工具条也提示“未选（整页当 1 条）”，故此处不强制要求 container。
const fieldError = computed(() => {
  if (!config.fields.length) return '请至少选择一个字段'
  if (config.detail.enabled && !linkFieldOptions.value.includes(config.detail.linkField)) return '请选择有效的详情链接字段'
  if (config.detail.enabled && !config.detail.fields.length) return '请先点选详情字段或关闭详情采集'
  const fields = config.detail.enabled ? [...config.fields, ...config.detail.fields] : config.fields
  const names = fields.map((item) => item.name.trim().toLowerCase())
  if (names.some((name) => !name)) return '请为每个字段填写名称'
  if (new Set(names).size !== names.length) return '列表和详情中的字段不能重名，否则会覆盖数据'
  return ''
})
const sampleEmpty = computed(() => (sample.value?.columns || []).filter((column) => sample.value.rows.every((row) => !String(row[column] ?? '').trim())))
const goExport = () => {
  if (fieldError.value) return ElMessage.warning(fieldError.value)
  if (!sampleAccepted.value) return ElMessage.warning('请先验证采集样本')
  if (run.done && (run.page > 1 || lastConfiguration !== JSON.stringify(buildCollectOptions()))) {
    Object.assign(run, { resultId: '', columns: [], rows: [], error: '', done: false, outputPath: '', total: 0, page: 0, success: false })
  }
  activeStep.value = STEP.RUN
}
const selectedResult = ref('')
const previousStep = ref(STEP.ENV)
const canReview = computed(() => !sampling.value && !env.installing && !run.starting && !run.running && !run.stopping && !pick.closing && !pick.starting && !(pick.active && activeStep.value === STEP.PICK))
const reviewResult = (id = '') => {
  if (!canReview.value) return ElMessage.info('当前操作完成后可查看已保存的结果')
  if (activeStep.value !== STEP.EXPORT) previousStep.value = activeStep.value
  selectedResult.value = id
  activeStep.value = STEP.EXPORT
}
const backToCollection = () => {
  activeStep.value = previousStep.value === STEP.ENV && env.installed ? STEP.PICK : previousStep.value
}
let lastConfiguration = ''

/* ============================================================
 * 步骤 4 —— 运行与结果
 * ============================================================ */
const run = reactive({
  requestedAt: 0,
  taskId: '',
  queued: false,
  resultId: '',
  starting: false,
  running: false,
  stopping: false,
  done: false,
  success: false,
  page: 0,
  total: 0,
  columns: [], // 动态列
  rows: [], // 预览数据
  outputPath: '',
  error: ''
})
const queueTask = computed(() => (run.taskId ? tasks.value.find((task) => task.id === run.taskId) : null))
const waitingInQueue = computed(() => run.queued && (!run.taskId || queueTask.value?.status === 'queued'))

// 组装采集选项：只传可编辑项（字段名/类型、翻页与详情开关、上限、导出）。
// 选择器全部由后端从同一浏览器会话的点选状态里取，无需前端来回传递。
const buildCollectOptions = () => ({
  sampleRevision: sample.value?.sampleRevision || '',
  fields: config.fields.map((f) => ({ id: f.id, name: f.name.trim(), attr: f.attr })),
  pagination: {
    enabled: config.pagination.enabled,
    maxPages: config.pagination.maxPages,
    waitMs: config.pagination.waitMs
  },
  detail: {
    enabled: config.detail.enabled,
    linkField: config.detail.linkField,
    fields: config.detail.fields.map((f) => ({ id: f.id, name: f.name.trim(), attr: f.attr }))
  },
  limit: config.limit,
  export: {}
})

const completedRows = async (data) => {
  if (Array.isArray(data.rows)) return data.rows
  if (!data.resultId) return []
  // A short collection can finish before the first poll. Only show a preview
  // belonging to this batch, even if another task has since started collecting.
  const live = await pyCall('webauto_run_status').catch(() => null)
  if (live?.ok && live.data?.resultId === data.resultId && live.data.done && Array.isArray(live.data.rows)) return live.data.rows
  const preview = await pyCall('webauto_result_preview', { resultId: data.resultId, limit: 50 }).catch(() => null)
  if (preview?.ok) return preview.data?.rows || []
  return run.resultId === data.resultId ? run.rows : []
}

const startRun = async () => {
  if (!ensurePyReady() || run.starting || run.running || run.stopping || pick.closing) return
  if (!pick.active) {
    activeStep.value = STEP.PICK
    return ElMessage.info('请重新打开网页并点选需要的内容')
  }
  if (run.done && run.page > 1) {
    sample.value = null
    sampleError.value = '请先在采集窗口返回目标起始页，再重新验证样本。'
    activeStep.value = STEP.FIELDS
    return
  }
  if (fieldError.value || !sampleAccepted.value) {
    activeStep.value = STEP.FIELDS
    return ElMessage.warning(fieldError.value || '配置已变更，请重新检查样本')
  }
  lastConfiguration = JSON.stringify(buildCollectOptions())
  run.resultId = ''
  run.starting = true
  run.stopping = false
  run.done = false
  run.success = false
  run.error = ''
  run.page = 0
  run.total = 0
  run.columns = []
  run.rows = []
  run.outputPath = ''
  run.requestedAt = Date.now()
  const requestedAt = run.requestedAt
  run.taskId = ''
  const api = window.pywebview.api
  run.queued = typeof api.task_submit === 'function' && typeof api.task_get === 'function'
  run.running = true
  pollRun()
  try {
    const { ok, message, data } = await callObservedTaskApi('webauto_collect', JSON.parse(lastConfiguration), (id) => {
      if (requestedAt !== run.requestedAt) return
      run.taskId = id
      // The user can press Stop before task_submit returns its id.
      if (run.stopping) requestStop(requestedAt)
    })
    clearTimer('run')
    if (data?.resultId || data?.done) {
      const rows = await completedRows(data)
      if (requestedAt !== run.requestedAt) return
      Object.assign(run, {
        resultId: data.resultId || '',
        total: data.total || 0,
        rows,
        columns: data.columns || [],
        done: true,
        success: !data.partial && ok,
        outputPath: data.outputPath || '',
        page: data.page || run.page,
        error: data.error || ''
      })
    }
    if (!ok || data?.partial) run.error = data?.error || message || '采集未完整结束，请检查已保存的记录'
    run.running = false
    run.stopping = false
  } catch (e) {
    run.error = e?.message || '采集失败，请检查网页会话和采集配置后重试'
  } finally {
    run.starting = false
    run.running = false
    run.stopping = false
    run.queued = false
    run.taskId = ''
    clearTimer('run')
  }
}

const pollRun = () => {
  clearTimer('run')
  const requestedAt = run.requestedAt
  timers.run = setInterval(async () => {
    try {
      if (waitingInQueue.value) return
      const { ok, data } = await pyCall('webauto_run_status')
      if (!ok || !data || !timers.run || requestedAt !== run.requestedAt) return
      if (Number(data.createdAt || 0) * 1000 < requestedAt) return
      run.running = !!data.running
      const isStopping = !!data.stopping
      run.page = data.page || 0
      run.total = data.total || 0
      if (Array.isArray(data.columns)) run.columns = data.columns
      if (Array.isArray(data.rows)) run.rows = data.rows
      if (data.resultId) run.resultId = data.resultId
      if (data.error) run.error = data.error
      if (data.done) {
        const wasStopping = run.stopping || isStopping
        clearTimer('run')
        run.running = false
        run.stopping = false
        run.done = true
        run.success = !!data.success
        run.outputPath = data.outputPath || ''
        if (run.success) {
          ElMessage.success(wasStopping ? '采集已停止，当前结果已保留，可继续导出' : '采集完成，请检查并导出结果')
        } else {
          ElMessage.error(run.error || '采集失败')
        }
      } else {
        // 停止请求发出后保持该状态，避免较早发出的轮询响应把按钮重新打开。
        run.stopping = run.stopping || isStopping
      }
    } catch (e) {
      /* 轮询偶发异常忽略 */
    }
  }, 1000)
}

const requestStop = async (requestedAt) => {
  const taskId = run.taskId
  try {
    const { ok, message, data } = taskId ? await pyCall('task_cancel', { id: taskId }) : await pyCall('webauto_stop')
    if (run.requestedAt !== requestedAt || !run.running) return
    if (!ok) {
      run.stopping = false
      ElMessage.error(message || '停止失败')
      return
    }
    ElMessage.info(data?.task?.status === 'canceled' ? '已取消排队中的采集' : '正在停止采集，已完成的记录会保留在本机')
  } catch (e) {
    if (run.requestedAt !== requestedAt || !run.running) return
    run.stopping = false
    ElMessage.error(e?.message || '停止失败')
  }
}

const stopRun = () => {
  if (!hasPyApi() || run.stopping || !run.running) return
  run.stopping = true
  // Never use the global session stop for an operation awaiting its queue id.
  if (!run.queued || run.taskId) requestStop(run.requestedAt)
}

const openOutput = () => {
  if (!run.outputPath) return
  if (!ensurePyReady()) return
  callApiRaw('system_pyOpenFile', run.outputPath)
}

const closeSession = async () => {
  if (run.starting || run.running || run.stopping) return
  if (await cancelPick()) ElMessage.success('已关闭采集浏览器')
}

/* ============================================================
 * 顶部步骤条配置
 * ============================================================ */
const STEPS_META = [
  { title: '准备环境', desc: '下载浏览器内核' },
  { title: '点选内容', desc: '在网页上点要采集的部分' },
  { title: '样本验证', desc: '核对字段与前 10 条数据' },
  { title: '正式采集', desc: '执行并检查结果' },
  { title: '核对与导出', desc: '选列、筛选、去重与导出' }
]

// 步骤切换时停止无关轮询
const goStep = (step) => {
  if (step !== STEP.ENV) clearTimer('install')
  if (step !== STEP.PICK) clearTimer('pick')
  if (step !== STEP.RUN) clearTimer('run')
  activeStep.value = step
}

watch(
  pendingWebResult,
  (resultId) => {
    if (!resultId) return
    pendingWebResult.value = ''
    reviewResult(resultId)
  },
  { immediate: true }
)
checkEnv()
</script>

<template>
  <div class="webauto">
    <!-- 顶部步骤条 -->
    <header class="wa-head">
      <div class="wa-title">
        <el-icon :size="20"><Monitor /></el-icon>
        <span>网页数据采集</span>
        <el-button v-if="activeStep !== STEP.EXPORT" style="margin-left: auto" :disabled="!canReview" size="small" @click="reviewResult()">查看本机采集记录</el-button>
      </div>
      <el-steps :active="activeStep" align-center finish-status="success" class="wa-steps">
        <el-step v-for="s in STEPS_META" :key="s.title" :title="s.title" :description="s.desc" />
      </el-steps>
    </header>

    <!-- 内容滚动区 -->
    <div class="wa-body">
      <!-- ============ 步骤 0：环境准备 ============ -->
      <section v-show="activeStep === STEP.ENV" class="wa-step">
        <div v-if="env.loading" class="wa-empty">
          <el-icon class="spin" :size="28"><Loading /></el-icon>
          <p>正在检测运行环境…</p>
        </div>

        <template v-else>
          <template v-if="env.checkError">
            <el-alert type="error" :closable="false" show-icon title="无法检测网页采集环境" :description="env.checkError" />
            <div class="wa-actions"><el-button type="primary" :icon="Loading" @click="checkEnv">重新检测</el-button></div>
          </template>

          <!-- Playwright 运行组件缺失 -->
          <template v-else-if="env.checked && !env.ready">
            <el-alert type="error" :closable="false" show-icon title="当前客户端缺少网页采集运行组件" description="桌面版请先重启客户端；如果仍无法使用，请安装最新版。若你正在本地开发，再运行 pnpm run init 安装依赖。" />
            <div class="wa-actions"><el-button type="primary" :icon="Loading" @click="checkEnv">重新检测</el-button></div>
          </template>

          <!-- 需要下载浏览器内核 -->
          <div v-else class="wa-card">
            <div class="wa-card-head">
              <el-icon :size="22"><Download /></el-icon>
              <div>
                <h4>{{ env.installed ? '浏览器内核已就绪' : '首次使用需要下载浏览器内核' }}</h4>
                <p class="muted">大约 150MB，只需下载这一次，以后就不用再下了。</p>
              </div>
            </div>

            <!-- 下载来源（国内/海外多地址，避免下载失败） -->
            <div class="wa-source">
              <div class="wa-source-row">
                <span class="wa-source-label">下载来源</span>
                <el-select v-model="env.source" :disabled="env.installing" class="wa-source-select">
                  <el-option v-for="s in displaySources" :key="s.id" :label="s.name" :value="s.id" />
                </el-select>
              </div>
              <el-input v-if="env.source === 'custom'" v-model="env.customHost" class="mt8" placeholder="镜像地址，如 https://cdn.npmmirror.com/binaries/playwright" :disabled="env.installing" clearable />
              <p class="muted hint mt8">国内用户建议选「npmmirror」镜像；若某个来源下载失败，换一个再试即可。</p>
            </div>

            <template v-if="env.installing || env.progress >= 0">
              <el-progress :percentage="env.progress < 0 ? 100 : env.progress" :indeterminate="env.progress < 0" :duration="2" :stroke-width="14" :status="env.installError ? 'exception' : undefined" />
              <p class="muted hint">{{ installProgressText }}</p>
            </template>

            <el-alert v-if="env.installError" type="error" :closable="false" show-icon :title="env.installError" class="mt" />

            <div class="wa-actions">
              <el-button type="primary" :icon="Download" :loading="env.installing" @click="startInstall">
                {{ env.installing ? '正在下载…' : env.installError ? '重新下载' : '开始下载' }}
              </el-button>
              <el-button :icon="Loading" plain :disabled="env.installing" @click="checkEnv">重新检测</el-button>
            </div>
          </div>
        </template>
      </section>

      <!-- ============ 步骤 1：点选网页内容 ============ -->
      <section v-show="activeStep === STEP.PICK" class="wa-step">
        <div class="wa-card">
          <h4>第一步：告诉我要采集哪个网页</h4>
          <p class="muted">输入网址，点下面的按钮会自动打开一个浏览器，你只要用鼠标点选页面上想要的内容即可。</p>
          <div class="field-row mt">
            <el-input v-model="pick.url" placeholder="例如：https://example.com/list" clearable :disabled="pick.active || pick.closing" />
            <el-button type="primary" :icon="Pointer" :loading="pick.starting" :disabled="pick.active || pick.closing" @click="startPick"> 打开浏览器开始点选 </el-button>
          </div>
        </div>

        <div v-if="pick.startError" class="mt">
          <el-alert type="error" :closable="false" show-icon title="浏览器点选未能继续" />
          <p class="wa-error-summary">{{ pickErrorSummary }}</p>
          <details class="wa-error-diagnostics">
            <summary>查看详细错误</summary>
            <pre class="wa-error-detail">{{ pick.startError }}</pre>
          </details>
          <div class="wa-actions">
            <el-button type="primary" :disabled="pick.closing" :loading="env.loading" @click="recoverPickEnvironment">重新检测浏览器内核</el-button>
            <el-button :loading="pick.starting || pick.closing" @click="retryPick">重试打开浏览器</el-button>
          </div>
        </div>

        <!-- 操作说明 -->
        <el-alert type="info" :closable="false" show-icon class="mt" title="操作很简单，跟着做就行：">
          <ol class="guide">
            <li>浏览器打开后，左上角会出现一个小工具条。</li>
            <li>① 先点一条列表里的内容（比如一条新闻），系统会自动找出页面上所有相似的条目。</li>
            <li>② 再挨个点你想要的内容（标题、价格、图片、链接…），每点一个就会变成一个字段。</li>
            <li>③ 如果列表有“下一页”，点一下那个翻页按钮（不需要可跳过）。</li>
            <li>④ 全部点完后，回到这里点“完成选取”。</li>
          </ol>
        </el-alert>

        <!-- 实时点选状态 -->
        <div v-if="pick.active" class="wa-card mt">
          <div class="wa-card-head between">
            <h4 class="row-center">
              <el-icon class="spin" :size="16"><Loading /></el-icon>&nbsp;{{ pick.closing ? '正在关闭点选窗口…' : '正在点选中…' }}
            </h4>
            <div>
              <el-button :icon="CircleClose" plain :loading="pick.closing" @click="cancelPick">取消</el-button>
              <el-button type="success" :icon="CircleCheck" :disabled="pick.closing" :loading="pick.finishing" @click="finishPick">完成选取</el-button>
            </div>
          </div>

          <el-alert v-if="!pick.state && !pick.startError" type="info" :closable="false" show-icon class="mt" title="正在启动浏览器并等待网页就绪" description="启动完成后会显示页面点选状态；若浏览器关闭或连接中断，这里会保留错误并提供重试。" />

          <!-- 列表块 -->
          <div class="pick-block">
            <span class="pick-label">已识别列表块：</span>
            <el-tag v-if="pick.state?.container" type="success" effect="light"> 共找到 {{ containerCount }} 条相似内容 </el-tag>
            <el-tag v-else type="info" effect="plain">还没点选 —— 请先点一条列表内容</el-tag>
          </div>

          <!-- 字段 -->
          <div class="pick-block">
            <span class="pick-label">已选字段：</span>
            <template v-if="pickFields.length">
              <el-tag v-for="f in pickFields" :key="f.id" class="pick-tag" effect="light">
                {{ f.name || '未命名' }}（{{ attrLabel(f.attr) }}）<em v-if="f.sample">：{{ f.sample }}</em>
              </el-tag>
            </template>
            <el-tag v-else type="info" effect="plain">还没选字段</el-tag>
          </div>

          <!-- 翻页 -->
          <div class="pick-block">
            <span class="pick-label">翻页按钮：</span>
            <el-tag v-if="hasPagination" type="success" effect="light">已设置</el-tag>
            <el-tag v-else type="info" effect="plain">未设置（可选）</el-tag>
          </div>

          <!-- 详情字段 -->
          <div v-if="pickDetailActive" class="pick-block">
            <span class="pick-label">详情页字段：</span>
            <template v-if="pickDetailFields.length">
              <el-tag v-for="f in pickDetailFields" :key="'d-' + f.id" class="pick-tag" type="warning" effect="light"> {{ f.name || '未命名' }}（{{ attrLabel(f.attr) }}） </el-tag>
            </template>
            <el-tag v-else type="info" effect="plain">还没选</el-tag>
          </div>
        </div>
      </section>

      <!-- ============ 步骤 2：配置字段与翻页 ============ -->
      <section v-show="activeStep === STEP.FIELDS" class="wa-step">
        <!-- 列表块（每条记录的范围，可选） -->
        <div class="wa-card">
          <div class="wa-card-head between">
            <h4>列表块（每条记录的范围）</h4>
            <el-button v-if="config.container" type="danger" link size="small" @click="config.container = ''">清除</el-button>
          </div>
          <p v-if="config.container" class="mono muted">{{ config.container }}</p>
          <p v-else class="muted">未选列表块 —— 将把整页当作 1 条记录采集。如需逐条采集列表，请点“上一步”先点选“①列表块”。</p>
        </div>

        <div class="wa-card mt">
          <h4>第二步：核对要采集的内容</h4>
          <p class="muted">字段名可以改成你看得懂的叫法。类型决定取“文字”还是“链接/图片地址”。</p>

          <el-table :data="config.fields" border size="small" class="mt" empty-text="还没有字段，请回到上一步点选">
            <el-table-column label="字段名" min-width="140">
              <template #default="{ row }">
                <el-input v-model="row.name" size="small" placeholder="如：标题" />
              </template>
            </el-table-column>
            <el-table-column label="类型" width="130">
              <template #default="{ row }">
                <el-select v-model="row.attr" size="small">
                  <el-option v-for="o in ATTR_OPTIONS" :key="o.value" :label="o.label" :value="o.value" />
                </el-select>
              </template>
            </el-table-column>
            <el-table-column label="定位规则" min-width="180" show-overflow-tooltip>
              <template #default="{ row }">
                <span class="mono muted">{{ row.selector }}</span>
              </template>
            </el-table-column>
            <el-table-column label="示例" min-width="120" show-overflow-tooltip>
              <template #default="{ row }">
                <span class="muted">{{ row.sample || '—' }}</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="70" align="center">
              <template #default="{ $index }">
                <el-button type="danger" link size="small" @click="removeField($index)">删除</el-button>
              </template>
            </el-table-column>
          </el-table>
        </div>

        <!-- 翻页设置 -->
        <div class="wa-card mt">
          <div class="wa-card-head between">
            <h4>自动翻页</h4>
            <el-switch v-model="config.pagination.enabled" />
          </div>
          <p class="muted">开启后，会自动点“下一页”继续采集，直到达到设定的页数。</p>
          <el-form v-if="config.pagination.enabled" label-width="120px" class="mt">
            <el-form-item label="最多采集页数">
              <el-input-number v-model="config.pagination.maxPages" :min="1" :max="500" />
            </el-form-item>
            <el-form-item label="每页等待(毫秒)">
              <el-input-number v-model="config.pagination.waitMs" :min="0" :max="20000" :step="100" />
              <span class="muted hint">&nbsp;网速慢可以调大一点，让页面加载完再采。</span>
            </el-form-item>
            <el-form-item label="下一页按钮">
              <span class="mono muted">{{ config.pagination.selector || '（未设置）' }}</span>
            </el-form-item>
          </el-form>
        </div>

        <!-- 详情页设置 -->
        <div class="wa-card mt">
          <div class="wa-card-head between">
            <h4>进入详情页采集更多内容</h4>
            <el-switch v-model="config.detail.enabled" />
          </div>
          <p class="muted">开启后，会点开每一条的详情页，再采集里面更详细的内容。</p>
          <template v-if="config.detail.enabled">
            <el-form label-width="120px" class="mt">
              <el-form-item label="用哪个链接进入">
                <el-select v-model="config.detail.linkField" placeholder="选择一个链接字段" style="width: 220px">
                  <el-option v-for="name in linkFieldOptions" :key="name" :label="name" :value="name" />
                </el-select>
                <span v-if="!linkFieldOptions.length" class="muted hint">&nbsp;没有“链接”类型的字段，请在上方把某个字段类型改成“链接地址”。</span>
              </el-form-item>
            </el-form>
            <el-table :data="config.detail.fields" border size="small" empty-text="详情页暂无字段（在点选时进入详情页选取）">
              <el-table-column label="字段名" min-width="140">
                <template #default="{ row }">
                  <el-input v-model="row.name" size="small" placeholder="如：正文" />
                </template>
              </el-table-column>
              <el-table-column label="类型" width="130">
                <template #default="{ row }">
                  <el-select v-model="row.attr" size="small">
                    <el-option v-for="o in ATTR_OPTIONS" :key="o.value" :label="o.label" :value="o.value" />
                  </el-select>
                </template>
              </el-table-column>
              <el-table-column label="定位规则" min-width="180" show-overflow-tooltip>
                <template #default="{ row }">
                  <span class="mono muted">{{ row.selector }}</span>
                </template>
              </el-table-column>
              <el-table-column label="操作" width="70" align="center">
                <template #default="{ $index }">
                  <el-button type="danger" link size="small" @click="removeDetailField($index)">删除</el-button>
                </template>
              </el-table-column>
            </el-table>
          </template>
        </div>

        <!-- 采集上限 -->
        <div class="wa-card mt">
          <el-form label-width="120px">
            <el-form-item label="最多采集条数">
              <el-input-number v-model="config.limit" :min="0" :max="100000" :step="50" />
              <span class="muted hint">&nbsp;填 0 表示不限制。建议先抓少量（如 50 条）试试效果，别一次抓太多。</span>
            </el-form-item>
          </el-form>
        </div>

        <div class="wa-actions end">
          <el-button :disabled="sampling" @click="goStep(STEP.PICK)">上一步</el-button>
          <el-button :loading="sampling" :disabled="Boolean(fieldError)" @click="validateSample">读取样本并检查</el-button>
          <el-button type="primary" :disabled="!sampleAccepted || Boolean(fieldError)" :icon="Setting" @click="goExport">下一步：正式采集</el-button>
        </div>
        <el-alert v-if="fieldError" type="warning" :closable="false" show-icon class="mt" :title="fieldError" />
        <el-alert v-else-if="sampleError" type="error" :closable="false" show-icon class="mt" title="样本验证未通过" :description="sampleError" />
        <el-alert v-else-if="sampleEmpty.length" type="warning" :closable="false" class="mt" :title="'样本中没有内容的列有 ' + sampleEmpty.join('、')" />
        <el-table v-if="sample" :data="sample.rows" max-height="300">
          <el-table-column v-for="column in sample.columns" :key="column" :label="column" min-width="160" show-overflow-tooltip>
            <template #default="{ row }">{{ row[column] }}</template>
          </el-table-column>
        </el-table>
      </section>

      <section v-if="activeStep === STEP.EXPORT" class="wa-step">
        <WebResultPanel :key="selectedResult" :initial-id="selectedResult" @back="backToCollection" />
      </section>

      <!-- ============ 步骤 4：运行与结果 ============ -->
      <section v-show="activeStep === STEP.RUN" class="wa-step">
        <div class="wa-card">
          <div class="wa-card-head between">
            <h4>第四步：开始采集</h4>
            <div>
              <el-button v-if="!run.running && !run.stopping" type="primary" :icon="VideoPlay" :loading="run.starting" :disabled="pick.closing" @click="startRun">
                {{ !pick.active ? '重新打开网页' : run.done && run.page > 1 ? '重新核对起始页' : run.done ? '重新采集' : '开始采集' }}
              </el-button>
              <el-button v-else type="danger" :icon="CircleClose" :loading="run.stopping" :disabled="run.stopping" @click="stopRun">
                {{ run.stopping ? '正在停止' : '停止' }}
              </el-button>
            </div>
          </div>

          <!-- 进度 -->
          <div v-if="run.running || run.stopping || run.done || run.total" class="run-stat">
            <el-tag v-if="run.running || run.stopping" :type="run.stopping ? 'warning' : 'primary'" effect="light">
              <el-icon class="spin"><Loading /></el-icon>&nbsp;{{ run.stopping ? '正在停止采集' : waitingInQueue ? '等待任务队列' : '采集中' }}
            </el-tag>
            <el-tag v-else-if="run.done && run.success" type="success" effect="light">已完成</el-tag>
            <el-tag v-else-if="run.done" type="danger" effect="light">已结束</el-tag>
            <span class="muted"
              >已采集 <b>{{ run.total }}</b> 条 · 第 <b>{{ run.page }}</b> 页</span
            >
          </div>

          <el-alert v-if="run.error" type="error" :closable="false" show-icon :title="run.error" class="mt" />

          <!-- 完成后的导出文件 -->
          <div v-if="run.done && run.success && run.outputPath" class="wa-result mt">
            <el-icon :size="20" color="var(--el-color-success)"><CircleCheck /></el-icon>
            <span class="muted">文件已保存到：</span>
            <span class="mono">{{ run.outputPath }}</span>
            <el-button type="primary" link :icon="Files" @click="openOutput">打开文件</el-button>
          </div>
        </div>

        <!-- 结果预览 -->
        <div class="wa-card mt">
          <h4>
            结果预览 <small v-if="run.total > run.rows.length">仅显示前 {{ run.rows.length }} 行，核对时可查看全部数据</small>
          </h4>
          <el-table v-if="run.columns.length" :data="run.rows" border size="small" height="360" class="mt" empty-text="暂无数据">
            <el-table-column v-for="col in run.columns" :key="col" :label="col" min-width="140" show-overflow-tooltip>
              <template #default="{ row }">{{ row[col] }}</template>
            </el-table-column>
          </el-table>
          <div v-else class="wa-empty">
            <el-icon :size="26"><Files /></el-icon>
            <p>点击“开始采集”后，这里会实时显示抓到的数据。</p>
          </div>
        </div>

        <div class="wa-actions between">
          <el-button :disabled="run.starting || run.running || pick.closing" @click="goStep(pick.active ? STEP.FIELDS : STEP.PICK)">{{ pick.active ? '返回样本验证' : '返回点选' }}</el-button>
          <el-button v-if="run.resultId && run.total && !run.running" type="primary" :disabled="!canReview" @click="reviewResult(run.resultId)">核对全部数据并导出</el-button>
          <el-button v-if="pick.active" type="warning" plain :loading="pick.closing" :disabled="run.starting || run.running" :icon="CircleClose" @click="closeSession">关闭采集窗口</el-button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.webauto {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  background: var(--ppx-bg-base);
}

/* 顶部 */
.wa-head {
  flex-shrink: 0;
  padding: 18px 24px 14px;
  border-bottom: 1px solid var(--ppx-glass-border);
  background: var(--ppx-glass-bg);
}
.wa-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 16px;
  font-weight: 600;
  color: var(--ppx-text-primary);
  margin-bottom: 14px;
}
.wa-steps {
  max-width: 920px;
  margin: 0 auto;
}

/* 内容滚动区 */
.wa-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  padding: 22px 24px 40px;
}
.wa-step {
  max-width: 880px;
  margin: 0 auto;
}

/* 卡片 */
.wa-card {
  background: var(--ppx-glass-bg);
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-lg);
  padding: 20px 22px;
}
.wa-card h4 {
  margin: 0 0 4px;
  font-size: 15px;
  font-weight: 600;
  color: var(--ppx-text-primary);
}
.wa-card-head {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 8px;
  color: var(--ppx-text-primary);
}
.wa-card-head.between {
  justify-content: space-between;
}
.wa-card-head h4 {
  margin: 0;
}

/* 文案 */
.muted {
  color: var(--ppx-text-muted);
  font-size: 13px;
}
.wa-error-detail {
  margin: 8px 0 0;
  color: var(--el-color-danger);
  font-size: 13px;
  overflow-wrap: anywhere;
  white-space: pre-wrap;
}
.wa-error-summary {
  margin: 8px 0 0;
  color: var(--el-color-danger);
  font-size: 13px;
}
.wa-error-diagnostics {
  margin-top: 8px;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.wa-error-diagnostics summary {
  cursor: pointer;
}
.hint {
  font-size: 12.5px;
}
.mono {
  font-family: 'SFMono-Regular', Consolas, monospace;
  font-size: 12px;
  word-break: break-all;
}

/* 行布局 */
.field-row {
  display: flex;
  gap: 10px;
  width: 100%;
}
.field-row .el-input {
  flex: 1;
}
.row-center {
  display: inline-flex;
  align-items: center;
}

/* 间距工具类 */
.mt {
  margin-top: 14px;
}
.mt8 {
  margin-top: 8px;
}

/* 下载来源选择 */
.wa-source {
  margin-top: 14px;
  padding: 12px 14px;
  background: var(--ppx-bg-hover);
  border-radius: var(--ppx-radius-md, 8px);
}
.wa-source-row {
  display: flex;
  align-items: center;
  gap: 10px;
}
.wa-source-label {
  flex: 0 0 auto;
  font-size: 13px;
  font-weight: 500;
  color: var(--ppx-text-secondary);
}
.wa-source-select {
  flex: 1;
}

/* 操作区 */
.wa-actions {
  display: flex;
  gap: 12px;
  margin-top: 16px;
}
.wa-actions.end {
  justify-content: flex-end;
  margin-top: 22px;
}

/* 操作指南列表 */
.guide {
  margin: 6px 0 0;
  padding-left: 18px;
  line-height: 1.9;
  font-size: 13px;
  color: var(--ppx-text-secondary);
}

/* 点选实时状态块 */
.pick-block {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 0;
  border-top: 1px dashed var(--ppx-glass-border);
}
.pick-label {
  font-size: 13px;
  color: var(--ppx-text-secondary);
  font-weight: 500;
  min-width: 92px;
}
.pick-tag em {
  font-style: normal;
  color: var(--ppx-text-muted);
}

/* 运行统计 */
.run-stat {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 14px;
  font-size: 13px;
}
.run-stat b {
  color: var(--ppx-text-primary);
}

/* 结果文件行 */
.wa-result {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 12px 14px;
  background: var(--ppx-bg-hover);
  border-radius: var(--ppx-radius-md, 8px);
}

/* 空态 */
.wa-empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  padding: 40px 0;
  color: var(--ppx-text-muted);
  font-size: 13px;
}

/* 加载旋转 */
.spin {
  animation: wa-spin 1s linear infinite;
}
@keyframes wa-spin {
  to {
    transform: rotate(360deg);
  }
}
</style>
