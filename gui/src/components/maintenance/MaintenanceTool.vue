<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { callApi, callApiRaw } from '@/utils/pyapi'
import { useInitialTab } from '@/composables/useInitialTab'
import { preferenceValue } from '@/utils/parameters'
import { isPreferenceKey } from '@/utils/restorePreferences'

const props = defineProps({ initialTab: { type: String, default: '' } })
const activeTab = useInitialTab(['health', 'backup', 'diagnostics'], () => props.initialTab, 'health', 'maintenance')

const loading = ref(false)
const showIssues = ref(false)
const health = reactive({ checks: [], healthy: null, appVersion: '', platform: '', restore: {} })
const backup = reactive({ outputDir: '', output: '', manifest: null, data: true, preferences: true, webSession: false })
const restore = reactive({
  filePath: '',
  manifest: null,
  impact: null,
  impactWithHistory: null,
  webSessionImpact: null,
  webSessionError: '',
  data: false,
  preferences: false,
  browserTasks: false,
  webSession: false
})
const browserHistory = computed(() => restore.manifest?.browserHistory || {})
const webSession = computed(() => restore.manifest?.webSession || { count: 0, totalBytes: 0 })
const dataFiles = computed(() => (restore.manifest?.fileCount || 0) - webSession.value.count)
const restoreImpact = computed(() => {
  const data = restore.data ? (restore.browserTasks ? restore.impactWithHistory : restore.impact) : null
  const session = restore.webSession ? restore.webSessionImpact : null
  return {
    add: (data?.add || 0) + (session?.add || 0),
    replace: (data?.replace || 0) + (session?.replace || 0),
    implicitState: data?.implicitState,
    examples: [...(data?.examples || []), ...(session?.examples || [])].slice(0, 12)
  }
})
const diagnostics = reactive({ includeHistory: false, outputDir: '', output: '', report: null, previewId: '' })
const core = computed(() => health.checks.filter((item) => item.required))
const optional = computed(() => health.checks.filter((item) => !item.required))
const needsCheck = (item) => !item.ok || item.partial
const issueCount = computed(() => health.checks.filter(needsCheck).length)
const groups = computed(() =>
  [
    { name: '核心检查', checks: core.value, required: true },
    { name: '可选能力', checks: optional.value, required: false }
  ].map((group) => ({
    ...group,
    good: group.checks.filter((item) => !needsCheck(item)).length,
    shown: group.checks.filter((item) => !showIssues.value || needsCheck(item))
  }))
)
const pending = computed(() => health.restore.pending || health.restore.preferencesReady)
const featureLinks = {
  ocr: ['图片识别', 'image', 'ocr'],
  ffmpeg: ['视频处理', 'video', 'compress'],
  libreoffice: ['查看本机文档格式', 'conversion', 'engine'],
  playwright: ['网页采集', 'webauto', 'collect'],
  flyingmouse: ['转换引擎', 'conversion', 'engine']
}
function navigate([, tool, feature]) {
  window.dispatchEvent(new CustomEvent('ppx-navigate', { detail: { tool, feature } }))
}
const timestamp = (value) => (value ? new Date(value * 1000).toLocaleString() : '未知')
function displayBytes(value) {
  if (value < 1024) return value + ' B'
  if (value < 1024 ** 2) return (value / 1024).toFixed(1) + ' KB'
  if (value < 1024 ** 3) return (value / 1024 ** 2).toFixed(1) + ' MB'
  return (value / 1024 ** 3).toFixed(2) + ' GB'
}

function collectPreferences() {
  const state = {}
  for (let index = 0; index < localStorage.length; index += 1) {
    const key = localStorage.key(index)
    if (!isPreferenceKey(key)) continue
    try {
      const value = preferenceValue(key, localStorage.getItem(key))
      if (value !== null) state[key] = value
    } catch {
      throw new Error('有无法读取的界面偏好，请先单独备份应用数据')
    }
  }
  return state
}

async function perform(action) {
  if (loading.value) return
  loading.value = true
  try {
    await action()
  } catch (error) {
    if (error !== 'cancel' && error !== 'close') ElMessage.error(error?.message || '操作未完成')
  } finally {
    loading.value = false
  }
}
async function request(method, ...params) {
  const response = await callApi(method, ...params)
  if (!response.ok) throw new Error(response.message || '操作失败')
  return response.data
}
const refreshHealth = () =>
  perform(async () => {
    Object.assign(health, await request('maintenance_health'))
    if (!issueCount.value) showIssues.value = false
  })
const refreshRestore = async () => {
  health.restore = await request('maintenance_restore_status')
}
const chooseDir = (target) =>
  perform(async () => {
    const path = await callApiRaw('system_pySelectDirDialog', target.outputDir || '')
    if (path) target.outputDir = path
  })
const locate = (path) => perform(() => request('system_revealFile', path))

const createBackup = () =>
  perform(async () => {
    const includeWebSession = backup.webSession
    const result = await request('maintenance_backup_create', {
      outputDir: backup.outputDir,
      includeData: backup.data,
      includeWebSession,
      frontendState: backup.preferences ? collectPreferences() : {}
    })
    backup.output = result.output
    backup.manifest = result.manifest
    backup.webSession = false
    if (includeWebSession && !result.manifest.webSession?.included) {
      ElMessage.warning('其他内容已备份，未找到可保存的网页会话文件')
      return
    }
    ElMessage.success('备份已创建，文件摘要校验通过')
  })
const inspectBackup = (path = '') =>
  perform(async () => {
    if (!path) {
      const files = await callApiRaw('system_pyCreateFileDialog', ['PPX 备份 (*.zip)'], '', false)
      path = files?.[0]?.path
    }
    if (!path) return
    restore.manifest = null
    const { manifest, impact, impactWithHistory, webSessionImpact, webSessionError, path: filePath } = await request('maintenance_backup_inspect', { filePath: path })
    const browserTasks = Boolean(manifest.browserHistory?.defaultRestore)
    Object.assign(restore, {
      filePath,
      manifest,
      impact,
      impactWithHistory,
      webSessionImpact,
      webSessionError,
      browserTasks,
      webSession: false,
      data: manifest.fileCount > (manifest.webSession?.count || 0) || browserTasks,
      preferences: impact.frontend > 0
    })
  })

const scheduleRestore = () =>
  perform(async () => {
    const summary = []
    if (restore.data || restore.webSession) summary.push('新增 ' + restoreImpact.value.add + ' 个文件，替换 ' + restoreImpact.value.replace + ' 个同名文件')
    if (restore.data && restore.browserTasks) summary.push('按任务编号合并旧版浏览器记录')
    if (restore.webSession) summary.push('恢复网页采集会话，可能改变登录状态')
    if (restore.preferences) summary.push('写入 ' + restore.impact.frontend + ' 项偏好')
    if (!summary.length) return
    const privacy = restore.webSession ? '安全备份也会保存本机已有的网页会话，ZIP 未加密。' : ''
    await ElMessageBox.confirm('按当前清单，将' + summary.join('，并') + '。下次启动时会先备份现有内容再恢复，重启前可以取消。' + privacy, '确认恢复范围', {
      type: 'warning',
      confirmButtonText: '安排下次启动恢复',
      cancelButtonText: '返回核对'
    })
    await request('maintenance_backup_restore', {
      filePath: restore.filePath,
      revision: restore.manifest.revision,
      restoreData: restore.data,
      restoreBrowserTasks: restore.data && restore.browserTasks,
      restoreWebSession: restore.webSession,
      restoreFrontend: restore.preferences,
      currentFrontend: restore.preferences ? collectPreferences() : {}
    })
    restore.manifest = null
    ElMessage.success('已安排恢复。完成手头工作后，请关闭所有 PPX 窗口再启动应用。')
    await refreshRestore()
  })
const cancelRestore = () =>
  perform(async () => {
    await request('maintenance_restore_cancel', { revision: health.restore.revision })
    await refreshRestore()
    ElMessage.success('已取消恢复，原始备份已保留')
  })
const skipPreferences = () =>
  perform(async () => {
    const { preferencesDigest, preferencesDamaged } = health.restore
    if (!preferencesDigest) return refreshRestore()
    const message = preferencesDamaged ? '移开损坏的恢复记录并保留原件。当前界面设置和已恢复的文件不受影响。' : '保留当前界面设置，停止重试写入这份备份中的偏好。已恢复的文件不受影响。'
    await ElMessageBox.confirm(message, '停止恢复界面偏好', {
      confirmButtonText: '保留当前设置',
      cancelButtonText: '返回'
    })
    try {
      await request('maintenance_restore_preferences', { discardDigest: preferencesDigest })
      ElMessage.success('已保留当前界面设置')
    } finally {
      await refreshRestore()
    }
  })

const previewReport = () =>
  perform(async () => {
    const { report, previewId } = await request('maintenance_diagnostics', { dryRun: true, includeHistory: diagnostics.includeHistory })
    Object.assign(diagnostics, { report, previewId, output: '' })
  })
const exportReport = () =>
  perform(async () => {
    const result = await request('maintenance_diagnostics', { outputDir: diagnostics.outputDir, previewId: diagnostics.previewId })
    diagnostics.output = result.output
    ElMessage.success('已将预览内容保存到本机')
  })
watch(
  () => diagnostics.includeHistory,
  () => Object.assign(diagnostics, { report: null, output: '', previewId: '' })
)
onMounted(refreshHealth)
</script>

<template>
  <div v-loading="loading" class="maintenance-tool">
    <el-tabs v-model="activeTab">
      <el-tab-pane label="健康检查" name="health">
        <div class="health-hero" :class="{ healthy: health.healthy, idle: health.healthy === null }">
          <div class="health-orb" aria-hidden="true">{{ health.healthy === null ? '…' : health.healthy ? '✓' : '!' }}</div>
          <div>
            <h3>{{ health.healthy === null ? '等待环境检查' : health.healthy ? '核心环境正常' : '有核心项目需要处理' }}</h3>
            <p v-if="health.checkedAt">{{ health.appVersion }} · {{ health.platform }} · 检查于 {{ timestamp(health.checkedAt) }}</p>
            <p v-else>只检查本机环境，结果不会上传。</p>
          </div>
          <el-button @click="refreshHealth">重新检查</el-button>
        </div>
        <div class="actions">
          <el-checkbox v-model="showIssues" :disabled="!issueCount">只看需要检查的项目（{{ issueCount }}）</el-checkbox>
          <el-button v-if="pending" link type="primary" @click="activeTab = 'backup'">查看待处理的恢复</el-button>
          <el-button v-if="health.recoveryBackup" link type="primary" @click="locate(health.recoveryBackup)">定位恢复前的备份</el-button>
          <el-button text @click="activeTab = 'diagnostics'">查看诊断报告选项</el-button>
        </div>
        <template v-for="group in groups" :key="group.name">
          <div v-if="group.shown.length">
            <h4>
              {{ group.name }} <span>{{ group.good }} / {{ group.checks.length }} 完全可用</span>
            </h4>
            <div class="check-grid">
              <article v-for="item in group.shown" :key="item.id" class="check-card">
                <el-tag :type="item.partial ? 'warning' : item.ok ? 'success' : group.required ? 'danger' : 'info'">{{ item.partial ? '部分可用' : item.ok ? '可用' : group.required ? '异常' : '未启用' }}</el-tag>
                <strong>{{ item.name }}</strong>
                <p>{{ item.detail }}</p>
                <el-button v-if="featureLinks[item.id]" link type="primary" @click="navigate(featureLinks[item.id])">{{ featureLinks[item.id][0] }} →</el-button>
              </article>
            </div>
          </div>
        </template>
      </el-tab-pane>

      <el-tab-pane label="备份与恢复" name="backup">
        <section v-if="health.restore.pending" class="panel-card notice">
          <template v-if="health.restore.paused">
            <h3>上次恢复未完成，已暂停自动恢复</h3>
            <p role="alert">{{ health.restore.pauseReason || '请先核对当前数据与恢复前保留的原件。' }}</p>
            <p v-if="health.restore.recoveryBackup" class="path">安全备份 {{ health.restore.recoveryBackup }}</p>
            <p v-if="health.restore.recoveryDirectory" class="path">原件目录 {{ health.restore.recoveryDirectory }}</p>
            <div class="actions">
              <el-button v-if="health.restore.recoveryBackup" text type="primary" @click="locate(health.restore.recoveryBackup)">定位安全备份</el-button>
              <el-button v-if="health.restore.recoveryDirectory" text type="primary" @click="locate(health.restore.recoveryDirectory)">定位原件目录</el-button>
            </div>
            <p>取消安排会保留当前文件及恢复前的原件。核对后可重新选择备份。</p>
          </template>
          <template v-else>
            <h3>{{ health.restore.available ? '已安排下次启动恢复' : '恢复文件不可用，请取消后重新选择' }}</h3>
            <p v-if="health.restore.available">请先关闭所有 PPX 窗口，再启动应用。仍有窗口使用当前数据目录时，恢复会顺延。</p>
          </template>
          <p v-if="health.restore.source">备份来源 {{ health.restore.source }}</p>
          <div class="actions">
            <el-tag v-if="health.restore.restoreData" type="info">应用数据</el-tag>
            <el-tag v-if="health.restore.restoreBrowserTasks" type="info">旧版浏览器任务</el-tag>
            <el-tag v-if="health.restore.restoreWebSession" type="warning">网页采集会话</el-tag>
            <el-tag v-if="health.restore.restoreFrontend" type="info">界面偏好</el-tag>
            <span>{{ timestamp(health.restore.requestedAt) }}</span>
            <el-button @click="cancelRestore">取消恢复安排</el-button>
          </div>
        </section>
        <section v-if="health.restore.preferencesReady" class="panel-card notice">
          <h3>{{ health.restore.preferencesDamaged ? '待恢复的界面偏好不可读取' : '仍有界面偏好未写入' }}</h3>
          <p v-if="!health.restore.preferencesDigest">请确认应用数据目录可以读取后，重新检查。</p>
          <p v-else-if="health.restore.preferencesDamaged">可移开损坏的记录并保留原件，之后可重新选择备份。</p>
          <p v-else>下次启动会重试。也可以放弃这部分恢复，保留当前设置。</p>
          <el-button @click="skipPreferences">{{ health.restore.preferencesDigest ? '保留当前设置' : '重新检查' }}</el-button>
        </section>
        <div class="two-panels">
          <section class="panel-card">
            <h3>创建备份</h3>
            <p>本地 ZIP 会校验 SHA-256 摘要。备份未加密，可能包含业务资料，请妥善保管。</p>
            <div class="scope">
              <el-checkbox v-model="backup.data">应用数据</el-checkbox>
              <p>包括数据库、任务、工作流、采集结果和文档索引，不含网页采集会话。原始文档和应用目录外的文件需另行保存。</p>
              <el-checkbox v-model="backup.preferences">界面偏好</el-checkbox>
              <p>主题、收藏、最近使用的工具、参数预设和操作习惯。</p>
              <el-checkbox v-model="backup.webSession">网页采集会话</el-checkbox>
              <p>可选，包含采集浏览器的本地配置，可能保存登录状态和 Cookie。建议先关闭采集浏览器。</p>
              <el-alert v-if="backup.webSession" title="会话文件将写入未加密的 ZIP，请勿与他人共享。" type="warning" :closable="false" />
            </div>
            <el-form label-position="top">
              <el-form-item label="保存目录">
                <el-input v-model="backup.outputDir" clearable placeholder="默认保存到应用备份目录">
                  <template #append><el-button @click="chooseDir(backup)">选择</el-button></template>
                </el-input>
              </el-form-item>
              <el-button type="primary" :disabled="!backup.data && !backup.preferences && !backup.webSession" @click="createBackup">创建备份</el-button>
            </el-form>
            <div v-if="backup.manifest" class="receipt">
              <strong>上次备份已校验</strong>
              <p>{{ backup.manifest.fileCount }} 个文件（{{ displayBytes(backup.manifest.totalBytes) }}） · {{ backup.manifest.frontendCount }} 项偏好</p>
              <el-tag :type="backup.manifest.webSession?.included ? 'warning' : 'info'">
                {{ backup.manifest.webSession?.included ? '含网页会话 · ' + backup.manifest.webSession.count + ' 个文件' : '未包含网页会话' }}
              </el-tag>
              <p>{{ backup.output }}</p>
              <div class="actions">
                <el-button @click="locate(backup.output)">定位文件</el-button>
                <el-button @click="inspectBackup(backup.output)">核对恢复范围</el-button>
              </div>
            </div>
            <el-button v-if="health.recoveryBackup" link type="primary" @click="locate(health.recoveryBackup)">定位本次恢复前的安全备份</el-button>
          </section>
          <section class="panel-card">
            <h3>从备份恢复</h3>
            <p>先核对影响范围。只替换恢复计划中的同名文件。导入旧版记录时也会更新工作台数据库。</p>
            <el-button @click="inspectBackup()">{{ restore.manifest ? '重新选择备份' : '选择并校验备份' }}</el-button>
            <template v-if="restore.manifest">
              <p class="path">{{ restore.filePath }}</p>
              <dl class="manifest">
                <div>
                  <dt>来源版本</dt>
                  <dd>{{ restore.manifest.appVersion || '未知' }}</dd>
                </div>
                <div>
                  <dt>创建时间</dt>
                  <dd>{{ timestamp(restore.manifest.createdAt) }}</dd>
                </div>
                <div>
                  <dt>完整性</dt>
                  <dd>
                    <el-tag :type="restore.manifest.integrity?.verified ? 'success' : 'warning'" effect="plain">{{ restore.manifest.integrity?.verified ? 'SHA-256 已验证' : '旧版 ZIP 兼容校验' }}</el-tag>
                  </dd>
                </div>
                <div>
                  <dt>网页采集会话</dt>
                  <dd>{{ webSession.count ? '包含 ' + webSession.count + ' 个文件（' + displayBytes(webSession.totalBytes) + '）' : '未包含' }}</dd>
                </div>
              </dl>
              <div class="scope">
                <el-checkbox v-model="restore.data" :disabled="!dataFiles && !browserHistory.count"
                  >应用数据<span v-if="dataFiles"> · {{ displayBytes(restore.impact.totalBytes) }}</span></el-checkbox
                >
                <el-checkbox v-if="browserHistory.count && dataFiles" v-model="restore.browserTasks" :disabled="!restore.data">合并旧版浏览器任务（{{ browserHistory.count }} 条）</el-checkbox>
                <p v-if="browserHistory.count && !dataFiles">来自旧版浏览器的任务历史，共 {{ browserHistory.count }} 条。</p>
                <p v-if="browserHistory.count && browserHistory.migrated">旧版曾迁移过历史。再次合并可能找回以前删除过的记录。</p>
                <p v-if="restore.data && restore.browserTasks">只补充工作台数据库中没有的任务编号，保留同编号记录，不重新执行任务。</p>
                <p v-if="browserHistory.skipped || browserHistory.damaged">跳过 {{ browserHistory.skipped }} 条无效任务、{{ browserHistory.damaged }} 份不可读的旧版历史。</p>
                <el-checkbox v-model="restore.preferences" :disabled="!restore.impact.frontend">界面偏好 · {{ restore.impact.frontend }} 项</el-checkbox>
                <template v-if="webSession.count">
                  <el-checkbox v-model="restore.webSession" :disabled="!restore.webSessionImpact">网页采集会话</el-checkbox>
                  <p v-if="restore.webSessionError">无法恢复网页会话，其他内容仍可单独恢复。{{ restore.webSessionError }}</p>
                  <p v-else-if="!restore.webSession">默认保留本机登录状态。网页采集结果随应用数据一起恢复。</p>
                  <p v-else>网页会话将新增 {{ restore.webSessionImpact.add }} 个文件，替换 {{ restore.webSessionImpact.replace }} 个同名文件。可能切换账号或需要重新登录。</p>
                </template>
                <p v-if="restore.data || restore.webSession">预计新增 {{ restoreImpact.add }} 个，替换 {{ restoreImpact.replace }} 个数据文件</p>
                <p v-if="restore.data && restoreImpact.implicitState">旧记录会先导入临时数据库，校验成功后再写回 workbench.sqlite3，保留本机其他类别的记录。</p>
                <details v-if="restoreImpact.examples.length">
                  <summary>查看前 {{ restoreImpact.examples.length }} 个文件</summary>
                  <div v-for="item in restoreImpact.examples" :key="item.path" class="example">
                    <el-tag size="small" :type="item.action === 'replace' ? 'warning' : 'success'">{{ item.action === 'replace' ? '替换' : '新增' }}</el-tag>
                    <span>{{ item.path }}</span
                    ><small>{{ item.size == null ? '导入旧记录' : displayBytes(item.size) }}</small>
                  </div>
                </details>
              </div>
              <el-button type="primary" :disabled="pending || (!restore.data && !restore.preferences && !restore.webSession)" @click="scheduleRestore">安排下次启动恢复</el-button>
            </template>
          </section>
        </div>
      </el-tab-pane>

      <el-tab-pane label="诊断报告" name="diagnostics">
        <section class="panel-card diagnostics-card">
          <h3>预览并导出诊断报告</h3>
          <p>仅保存版本、运行环境和各项能力状态。报告不会附上路径、文件名、输入参数、正文或原始错误。</p>
          <el-checkbox v-model="diagnostics.includeHistory">附上最近的任务与工作流摘要（各最多 20 条）</el-checkbox>
          <div class="actions">
            <el-button :type="diagnostics.report ? 'default' : 'primary'" @click="previewReport">{{ diagnostics.report ? '更新预览' : '生成预览' }}</el-button>
            <span v-if="diagnostics.report">生成于 {{ timestamp(diagnostics.report.createdAt) }}</span>
          </div>
          <template v-if="diagnostics.report">
            <pre tabindex="0" aria-label="待保存的诊断内容">{{ JSON.stringify(diagnostics.report, null, 2) }}</pre>
            <el-form label-position="top">
              <el-form-item label="保存目录">
                <el-input v-model="diagnostics.outputDir" placeholder="默认保存到下载目录">
                  <template #append><el-button @click="chooseDir(diagnostics)">选择</el-button></template>
                </el-input>
              </el-form-item>
              <el-button type="primary" @click="exportReport">保存此预览为 JSON</el-button>
              <el-button v-if="diagnostics.output" @click="locate(diagnostics.output)">定位报告</el-button>
            </el-form>
            <p v-if="diagnostics.output" class="path">{{ diagnostics.output }}</p>
          </template>
        </section>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.maintenance-tool {
  height: 100%;
  overflow: auto;
  box-sizing: border-box;
  padding: 18px 22px 30px;
}
.health-hero,
.panel-card {
  border: 1px solid var(--ppx-glass-border);
  border-radius: 15px;
  background: var(--ppx-bg-elevated);
  padding: 20px;
}
.health-hero {
  display: grid;
  grid-template-columns: 54px 1fr auto;
  gap: 16px;
  align-items: center;
  border-left: 4px solid #e6a23c;
}
.health-hero.healthy {
  border-left-color: #32a46f;
}
.health-orb {
  width: 50px;
  height: 50px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  color: white;
  background: #e6a23c;
  font-size: 26px;
  font-weight: 800;
}
.healthy .health-orb {
  background: #32a46f;
}
h3 {
  margin: 0 0 5px;
}
h4 {
  margin: 20px 0 10px;
}
p {
  color: var(--ppx-text-muted);
  margin: 0;
  line-height: 1.6;
}
.check-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 10px;
}
.check-card {
  border: 1px solid var(--ppx-glass-border);
  border-radius: 11px;
  padding: 14px;
  background: var(--ppx-bg-elevated);
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 8px;
  align-items: center;
}
.check-card p {
  grid-column: 1 / -1;
  font-size: 12px;
  overflow-wrap: anywhere;
}
.two-panels {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: start;
  gap: 18px;
}
.panel-card > p {
  margin-bottom: 18px;
}
.manifest {
  border: 1px solid var(--ppx-glass-border);
  border-radius: 10px;
  margin: 14px 0;
  padding: 10px;
}
.manifest div {
  display: flex;
  justify-content: space-between;
  gap: 14px;
  padding: 7px;
}
.manifest dt {
  color: var(--ppx-text-muted);
}
.manifest dd {
  margin: 0;
}
.diagnostics-card {
  max-width: 820px;
}
.diagnostics-card .el-form {
  margin-top: 18px;
}
.health-hero.idle {
  border-left-color: var(--ppx-glass-border);
}
.idle .health-orb {
  background: var(--ppx-text-muted);
}
.check-card .el-button {
  grid-column: 1 / -1;
  justify-self: start;
}
.actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 14px;
  margin-top: 12px;
}
.actions .el-button {
  margin: 0;
}
.notice,
.scope {
  margin-bottom: 18px;
}
.notice {
  border-left: 4px solid var(--el-color-warning);
}
.scope,
.receipt,
pre {
  padding: 12px 14px;
  background: var(--el-fill-color-lighter);
  border-radius: 10px;
}
.panel-card {
  min-width: 0;
  overflow-wrap: anywhere;
}
.receipt,
.path {
  margin-top: 14px;
}
.receipt p,
.scope p,
h4 span,
.actions span,
small {
  font-size: 12px;
  font-weight: 400;
  color: var(--ppx-text-muted);
}
.scope .el-checkbox {
  display: flex;
  width: fit-content;
}
.scope p {
  margin-bottom: 6px;
}
h4 span {
  margin-left: 8px;
}
details {
  margin: 8px 0;
}
summary {
  font-size: 13px;
  color: var(--el-color-primary);
  cursor: pointer;
}
.example {
  display: grid;
  grid-template-columns: auto 1fr auto;
  gap: 8px;
  margin-top: 8px;
  font-size: 12px;
}
pre {
  max-height: min(38vh, 360px);
  overflow: auto;
  font-size: 12px;
  line-height: 1.6;
  user-select: text;
  white-space: pre-wrap;
}
@media (max-width: 850px) {
  .two-panels {
    grid-template-columns: 1fr;
  }
  .health-hero {
    grid-template-columns: 50px 1fr;
  }
  .health-hero > .el-button {
    grid-column: 2;
    justify-self: start;
  }
}
</style>
