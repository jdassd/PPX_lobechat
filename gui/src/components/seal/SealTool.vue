<template>
  <div class="tool-scroll">
    <div v-if="state.locked" class="panel lock-panel">
      <header>
        <h4>印章图形</h4>
        <p>请输入访问密码，进入本地 PNG 图形编辑器。</p>
      </header>
      <el-form label-width="88px" @submit.prevent="unlockSeal">
        <el-form-item label="访问密码">
          <el-input v-model="state.password" type="password" autocomplete="off" placeholder="请输入访问密码" show-password />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" native-type="submit">进入编辑器</el-button>
        </el-form-item>
        <el-alert v-if="state.passwordError" type="error" :closable="false" show-icon>{{ state.passwordError }}</el-alert>
      </el-form>
    </div>

    <div v-else class="seal-tool">
      <section class="panel config-panel">
        <header>
          <h4>模板与文字</h4>
          <p>文字沿圆弧或椭圆弧排列。清空任一行即可隐藏对应文字。</p>
        </header>
        <el-form :model="state.form" label-width="100px" :disabled="activity === 'export'">
          <el-form-item label="模板">
            <div class="field-row">
              <el-radio-group v-model="state.template">
                <el-radio-button value="round">圆形</el-radio-button>
                <el-radio-button value="ellipse">椭圆形</el-radio-button>
              </el-radio-group>
              <label v-if="state.template === 'ellipse'">
                高宽比
                <el-input-number v-model="state.form.ellipseRatio" :min="0.45" :max="0.95" :step="0.01" :precision="2" controls-position="right" />
              </label>
            </div>
          </el-form-item>
          <el-form-item v-for="line in lines" :key="line.text" :label="line.label">
            <el-input v-model="state.form[line.text]" :maxlength="128" clearable placeholder="留空隐藏" />
          </el-form-item>
          <el-form-item label="颜色">
            <div class="field-row">
              <el-color-picker v-model="state.form.color" :predefine="predefinedColors" color-format="hex" aria-label="印章颜色" />
              <label>
                不透明度
                <el-input-number v-model="state.form.alpha" :min="30" :max="255" :precision="0" controls-position="right" />
              </label>
              <span class="hint">{{ Math.round(((state.form.alpha || 220) * 100) / 255) }}%</span>
              <el-switch v-model="state.form.starEnabled" active-text="五角星" />
            </div>
          </el-form-item>
        </el-form>

        <el-collapse class="details">
          <el-collapse-item title="外环与五角星" name="outline">
            <p class="hint">以下尺寸按基础画布计算，设置导出宽度会等比缩放图形。</p>
            <div class="outline-grid">
              <div v-for="field in outline" :key="field.key">
                <label>{{ field.label }}（px）</label>
                <el-slider v-model="state.form[field.key]" show-input :min="field.min" :max="field.max" :aria-label="field.label" :disabled="activity === 'export' || (field.key === 'starRadius' && !state.form.starEnabled)" />
              </div>
            </div>
          </el-collapse-item>
          <el-collapse-item title="字体与文字排版" name="type">
            <el-form label-width="84px" :disabled="activity === 'export'">
              <el-form-item v-for="font in fonts" :key="font.key" :label="font.label">
                <div class="file-row">
                  <el-input v-model="state.form[font.key]" readonly placeholder="自动使用本机字体" />
                  <el-button @click="selectResource(font.key)">选择</el-button>
                  <el-button v-if="state.form[font.key]" text @click="state.form[font.key] = ''">重置</el-button>
                </div>
              </el-form-item>
            </el-form>
            <div class="type-grid">
              <fieldset v-for="line in lines" :key="line.text" :disabled="activity === 'export' || !state.form[line.text]">
                <legend>{{ line.label }}</legend>
                <label>
                  字号
                  <el-input-number v-model="state.form['fontSize' + line.field]" :min="line.min" :max="line.max" :precision="0" controls-position="right" />
                </label>
                <label>
                  字宽比例
                  <el-input-number v-model="state.form['fontRatio' + line.field]" :min="0.3" :max="line.maxRatio" :step="0.05" :precision="2" controls-position="right" />
                </label>
                <label>
                  描边
                  <el-input-number v-model="state.form['stroke' + line.field]" :min="0" :max="4" :precision="0" controls-position="right" />
                </label>
                <label>
                  {{ line.spanLabel }}
                  <el-input-number v-model="state.form[line.angle]" :min="1" :max="line.maxAngle" :precision="0" controls-position="right" />
                </label>
                <label v-if="line.field === 'Middle'">
                  中心位置
                  <el-input-number v-model="state.form.middleRadius" :min="60" :max="260" :precision="0" controls-position="right" />
                </label>
              </fieldset>
            </div>
          </el-collapse-item>
          <el-collapse-item title="纹理图片" name="texture">
            <p class="hint">用图片的明暗控制纹理，深色区域会变淡。透明区域保留原色。</p>
            <el-form label-width="84px" :disabled="activity === 'export'">
              <el-form-item label="纹理文件">
                <div class="file-row">
                  <el-input v-model="state.form.texturePath" readonly placeholder="可选本地图片" />
                  <el-button @click="selectResource('texturePath')">选择</el-button>
                  <el-button v-if="state.form.texturePath" text @click="state.form.texturePath = ''">清除</el-button>
                </div>
              </el-form-item>
              <el-form-item v-if="state.form.texturePath" label="强度（%）">
                <el-slider v-model="state.form.textureStrength" show-input :min="0" :max="100" />
              </el-form-item>
            </el-form>
          </el-collapse-item>
        </el-collapse>

        <header>
          <h4>PNG 输出</h4>
          <p>分辨率决定打印参考尺寸，像素数量由导出宽度决定。</p>
        </header>
        <el-form label-width="100px" :disabled="activity === 'export'">
          <el-form-item label="背景">
            <el-radio-group v-model="state.form.background">
              <el-radio-button value="transparent">透明</el-radio-button>
              <el-radio-button value="white">白色</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item label="导出宽度">
            <div class="field-row">
              <el-switch v-model="state.customWidth" active-text="自定义" />
              <label v-if="state.customWidth">
                <el-input-number v-model="state.form.outputWidth" :min="64" :max="4096" :precision="0" controls-position="right" aria-label="导出宽度" />
                px
              </label>
              <span v-else class="hint">随基础画布调整 · {{ baseWidth }} px</span>
            </div>
          </el-form-item>
          <el-form-item label="分辨率">
            <div class="field-row">
              <el-input-number v-model="state.form.outputDpi" :min="36" :max="2400" :precision="0" controls-position="right" />
              <span>DPI</span>
            </div>
          </el-form-item>
          <el-form-item label="输出目录">
            <div class="file-row">
              <el-input v-model="state.outputDir" placeholder="默认下载目录下的 seals 文件夹" readonly />
              <el-button @click="selectOutputDir">选择</el-button>
              <el-button v-if="state.outputDir" text @click="state.outputDir = ''">重置</el-button>
            </div>
          </el-form-item>
          <el-form-item label="文件名">
            <el-input v-model="state.outputName" clearable placeholder="留空按时间命名，遇到同名文件自动编号" />
          </el-form-item>
        </el-form>
      </section>

      <section class="panel preview-panel">
        <div class="preview-heading">
          <h4>导出预览</h4>
          <el-switch v-model="state.autoPreview" active-text="自动刷新" />
        </div>
        <div class="preview-stage" :aria-busy="activity === 'preview'">
          <el-image v-if="state.preview" :src="state.preview" :preview-src-list="[state.preview]" fit="contain" alt="印章图形预览" preview-teleported />
          <span v-else>{{ activity === 'preview' ? '正在绘制…' : '请生成预览，核对文字与图形' }}</span>
        </div>
        <p class="specs">{{ width }} × {{ height }} px · {{ dpi }} DPI · 约 {{ printSize }} mm</p>
        <el-alert v-if="error" type="error" :closable="false" show-icon>{{ error }}</el-alert>
        <el-alert v-for="warning in state.previewWarnings" :key="warning" type="warning" :closable="false" show-icon>{{ warning }}</el-alert>
        <div class="actions">
          <el-button text :disabled="Boolean(activity)" @click="resetDefaults">恢复默认</el-button>
          <el-button :loading="activity === 'preview'" :disabled="activity === 'export'" @click="runPreview">生成预览</el-button>
          <el-button type="primary" :loading="activity === 'export'" :disabled="activity === 'preview'" @click="runExport">导出 PNG</el-button>
        </div>
        <div v-if="state.resultPath" class="last-output">
          <p>上次导出</p>
          <el-link type="primary" @click="openOutput">{{ state.resultPath }}</el-link>
          <ResultActions v-if="state.resultAssets.length" :assets="state.resultAssets" :source-task-id="state.resultTaskId" />
        </div>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { callApi, callApiRaw } from '@/utils/pyapi'
import { useDraft } from '@/utils/workspace'
import ResultActions from '../shared/ResultActions.vue'

const predefinedColors = ['#d4252c', '#9f1425', '#12345e', '#166254', '#3d3846', '#000000']
const SEAL_UNLOCK_PASSWORD = 'Jd_251114'

const lines = [
  { field: 'Top', text: 'topText', label: '上环文字', min: 24, max: 160, maxRatio: 1.2, angle: 'topAngle', spanLabel: '覆盖角（°）', maxAngle: 360 },
  { field: 'Middle', text: 'middleText', label: '中心文字', min: 20, max: 120, maxRatio: 1.2, angle: 'middleAngle', spanLabel: '展开角（°）', maxAngle: 179 },
  { field: 'Bottom', text: 'bottomText', label: '下环文字', min: 12, max: 80, maxRatio: 1.5, angle: 'bottomAngle', spanLabel: '覆盖角（°）', maxAngle: 360 }
]
const outline = [
  { label: '外环半径', key: 'outerRadius', min: 120, max: 400 },
  { label: '画布留白', key: 'edge', min: 2, max: 40 },
  { label: '外环粗细', key: 'border', min: 6, max: 40 },
  { label: '五角星半径', key: 'starRadius', min: 30, max: 200 }
]
const fonts = [
  { label: '中文字体', key: 'fontChinesePath' },
  { label: '英文字体', key: 'fontLatinPath' }
]

const makeDefaultForm = () => ({
  topText: '本地图形示例',
  middleText: '示例',
  bottomText: 'DESIGN',
  color: '#d4252c',
  alpha: 220,
  ellipseRatio: 0.72,
  outerRadius: 240,
  edge: 8,
  border: 14,
  starRadius: 86,
  middleRadius: 150,
  starEnabled: true,
  fontSizeTop: 86,
  fontSizeMiddle: 60,
  fontSizeBottom: 32,
  fontRatioTop: 0.66,
  fontRatioMiddle: 0.72,
  fontRatioBottom: 1,
  topAngle: 270,
  middleAngle: 72,
  bottomAngle: 60,
  strokeTop: 2,
  strokeMiddle: 1,
  strokeBottom: 1,
  texturePath: '',
  textureStrength: 100,
  fontChinesePath: '',
  fontLatinPath: '',
  outputWidth: 1024,
  outputDpi: 300,
  background: 'transparent'
})

const state = useDraft('seal/SealTool/state', {
  template: 'round',
  form: makeDefaultForm(),
  customWidth: false,
  autoPreview: true,
  preview: '',
  previewWarnings: [],
  outputDir: '',
  outputName: '',
  resultPath: '',
  resultAssets: [],
  resultTaskId: '',
  locked: true,
  password: '',
  passwordError: ''
})

const activity = ref('')
const error = ref('')
const baseWidth = computed(() => ((state.form.outerRadius || 240) + (state.form.edge || 8)) * 2)
const width = computed(() => (state.customWidth && state.form.outputWidth) || baseWidth.value)
const height = computed(() => (state.template === 'ellipse' ? Math.round(width.value * (state.form.ellipseRatio || 0.72)) : width.value))
const dpi = computed(() => state.form.outputDpi || 300)
const printSize = computed(() => [width.value, height.value].map((value) => ((value / dpi.value) * 25.4).toFixed(1)).join(' × '))
const settings = computed(() => ({
  ...state.form,
  template: state.template,
  outputWidth: state.customWidth ? state.form.outputWidth : null
}))

let revision = 0
let timer
let disposed = false
let refreshPending = false

function requestRefresh() {
  clearTimeout(timer)
  if (state.locked || !state.autoPreview || disposed) return
  timer = setTimeout(() => {
    if (activity.value) refreshPending = true
    else runPreview()
  }, 450)
}

watch(
  settings,
  () => {
    revision += 1
    state.preview = ''
    state.previewWarnings = []
    error.value = ''
    requestRefresh()
  },
  { flush: 'sync' }
)
watch(() => state.autoPreview, requestRefresh)
onMounted(() => {
  if (!state.locked && !state.preview) requestRefresh()
})
onBeforeUnmount(() => {
  disposed = true
  clearTimeout(timer)
})

async function render(mode) {
  if (state.locked || activity.value || disposed) return
  clearTimeout(timer)
  refreshPending = false
  const version = revision
  const exporting = mode === 'export'
  const payload = { ...settings.value, mode }
  if (exporting) Object.assign(payload, { outputDir: state.outputDir, outputName: state.outputName })
  error.value = ''
  activity.value = mode
  try {
    const { ok, data, message } = await callApi(exporting ? 'seal_generate' : 'seal_generate_preview', payload)
    if (disposed || (!exporting && version !== revision)) return
    if (!ok) throw new Error(message || '未能生成图片')
    if (version === revision) {
      if (data.preview?.startsWith('data:image/png;base64,')) state.preview = data.preview
      state.previewWarnings = data.warnings || []
    }
    if (exporting && data.output) {
      state.resultPath = data.output
      state.resultAssets = data.outputAssets || []
      state.resultTaskId = data.taskId || ''
      ElMessage.success('已导出 PNG 图片')
    }
  } catch (reason) {
    if (!disposed && (exporting || version === revision)) error.value = reason?.message || '未能生成图片'
  } finally {
    activity.value = ''
    if (refreshPending) requestRefresh()
  }
}

const runPreview = () => render('preview')
const runExport = () => render('export')

const selectResource = async (key) => {
  const filter = key === 'texturePath' ? ['图片 (*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tif;*.tiff)'] : ['字体 (*.ttf;*.ttc;*.otf)']
  try {
    const files = await callApiRaw('system_pyCreateFileDialog', filter, '', false)
    const file = files?.[0]
    if (file && !disposed) state.form[key] = typeof file === 'string' ? file : file.path
  } catch (reason) {
    ElMessage.error(reason?.message || '无法选择文件')
  }
}

const selectOutputDir = async () => {
  try {
    const dir = await callApiRaw('system_pySelectDirDialog', state.outputDir)
    if (dir && !disposed) state.outputDir = dir
  } catch (reason) {
    ElMessage.error(reason?.message || '无法选择目录')
  }
}

const openOutput = async () => {
  try {
    const { ok, message } = await callApi('system_pyOpenFile', state.resultPath)
    if (!ok && message) ElMessage.error(message)
  } catch (reason) {
    ElMessage.error(reason?.message || '无法打开文件')
  }
}

const unlockSeal = () => {
  if (!state.password) {
    state.passwordError = '请输入访问密码'
    ElMessage.warning('请输入访问密码')
    return
  }
  if (state.password === SEAL_UNLOCK_PASSWORD) {
    state.locked = false
    state.passwordError = ''
    const needPreview = !state.preview
    state.password = ''
    if (needPreview) {
      runPreview()
    }
  } else {
    state.passwordError = '密码错误，无法访问印章图形编辑器'
    ElMessage.error('密码错误')
  }
}

const resetDefaults = () => {
  state.template = 'round'
  state.customWidth = false
  Object.assign(state.form, makeDefaultForm())
  runPreview()
}
</script>

<style scoped>
.tool-scroll {
  height: 100%;
  overflow-y: auto;
  padding: 20px;
}

.lock-panel {
  max-width: 520px;
  margin: 40px auto;
}

.seal-tool {
  display: grid;
  grid-template-columns: minmax(0, 1.4fr) minmax(320px, 0.8fr);
  gap: 18px;
  max-width: 1260px;
  margin: 0 auto;
  align-items: start;
}

.config-panel,
.preview-panel,
.last-output {
  min-width: 0;
}

.preview-panel {
  position: sticky;
  top: 0;
}

.preview-heading,
.actions,
.field-row,
.file-row,
label {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.preview-heading,
fieldset label {
  justify-content: space-between;
}

.preview-heading h4 {
  margin: 0;
}

.field-row :deep(.el-input-number),
.type-grid :deep(.el-input-number) {
  width: 112px;
}

.file-row {
  width: 100%;
}

.file-row :deep(.el-input) {
  flex: 1 1 160px;
}

.file-row :deep(.el-button),
.actions :deep(.el-button) {
  margin: 0;
}

.hint,
.specs,
.preview-stage,
.last-output p {
  font-size: 13px;
  color: var(--ppx-text-secondary);
}

.details {
  margin-bottom: 24px;
}

.outline-grid,
.type-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 238px), 1fr));
  gap: 16px;
}

.outline-grid > div {
  min-width: 0;
  padding: 0 8px;
}

fieldset {
  border-radius: var(--ppx-radius-md);
  border: 1px solid var(--ppx-glass-border);
  padding: 10px;
  min-width: 0;
}

fieldset label + label {
  margin-top: 6px;
}

.preview-stage {
  margin-top: 16px;
  padding: 16px;
  display: grid;
  place-items: center;
  min-height: 200px;
  aspect-ratio: 1;
  border-radius: var(--ppx-radius-md);
  border: 1px solid var(--ppx-glass-border);
  background-color: #fff;
  color: #58606f;
  background-image: conic-gradient(#edf0f5 25%, transparent 0 50%, #edf0f5 0 75%, transparent 0);
  background-size: 20px 20px;
}

.preview-stage :deep(.el-image) {
  width: 100%;
  height: 100%;
  object-fit: contain;
}

.preview-panel :deep(.el-alert) {
  margin-bottom: 8px;
}

.last-output {
  margin-top: 18px;
  border-top: 1px solid var(--ppx-glass-border);
}

.last-output :deep(.el-link) {
  max-width: 100%;
  overflow-wrap: anywhere;
  margin-bottom: 10px;
}

@media (max-width: 1040px) {
  .seal-tool {
    grid-template-columns: minmax(0, 1fr);
  }

  .preview-panel {
    position: static;
  }

  .preview-stage {
    aspect-ratio: auto;
    height: 300px;
  }
}

@media (max-height: 780px) {
  .preview-panel {
    position: static;
  }
}
</style>
