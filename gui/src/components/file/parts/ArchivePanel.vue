<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { incomingRouteId, mergeFileQueue, useDraft } from '../../../utils/workspace'
import { callApi, callTaskApi, callApiRaw, selectInputFiles } from '@/utils/pyapi'
import ResultActions from '../../shared/ResultActions.vue'
import FileReview from './FileReview.vue'
import { openPath, readableSize, ready, useFileSelection } from './useFileBatch'

const archive = useDraft('file/parts/ArchivePanel/archive', {
  items: [],
  format: 'zip',
  archiveName: '',
  password: '',
  outputDir: '',
  baseDir: '',
  zipLevel: 'normal',
  encryptNames: false
})
const extract = useDraft('file/parts/ArchivePanel/extract', {
  archiveFile: null,
  targetDir: '',
  password: '',
  conflictPolicy: 'rename'
})
const incomingArchive = computed(() => incomingRouteId.value === 'file/archive/extract')
const activity = ref('')
const busy = computed(() => !!activity.value)
const packed = shallowRef(null)
const extracted = shallowRef(null)
const packError = ref('')
const extractError = ref('')
const queuePage = ref(1)
const entryPage = ref(1)
const entryFilter = ref('')
const pageSize = 40
const filePath = (item) => (typeof item === 'string' ? item : item?.path || '')
const filename = (item) => item.filename || filePath(item).split(/[\\/]/).pop() || filePath(item)
const queue = computed(() => archive.items.slice((queuePage.value - 1) * pageSize, queuePage.value * pageSize))
const members = computed(() => {
  const filter = entryFilter.value.trim().toLocaleLowerCase()
  return (packed.value?.members || []).filter((entry) => !filter || entry.name.toLocaleLowerCase().includes(filter))
})
const memberPage = computed(() => members.value.slice((entryPage.value - 1) * pageSize, entryPage.value * pageSize))
const extractRows = computed(() => extracted.value?.previewRows || [])
const { selected, requiresPreview, beginRequest, refreshSelection } = useFileSelection(extract, () => filePath(extract.archiveFile), extractRows)
const needsPreview = computed(() => requiresPreview.value && !extracted.value?.dryRun)
const packArgs = computed(() => ({
  items: archive.items.map(filePath),
  format: archive.format,
  archiveName: archive.archiveName,
  outputDir: archive.outputDir,
  baseDir: archive.baseDir,
  password: archive.format === '7z' ? archive.password : '',
  ...(archive.format === '7z' ? { encryptNames: archive.encryptNames } : { zipLevel: archive.zipLevel })
}))
const extractArgs = computed(() => ({
  archiveFile: filePath(extract.archiveFile),
  targetDir: extract.targetDir,
  password: extract.password,
  conflictPolicy: extract.conflictPolicy
}))
let disposed = false
watch(
  packArgs,
  () => {
    packed.value = null
    packError.value = ''
    entryPage.value = 1
    entryFilter.value = ''
    queuePage.value = Math.min(queuePage.value, Math.max(1, Math.ceil(archive.items.length / pageSize)))
  },
  { flush: 'sync' }
)
watch(entryFilter, () => {
  entryPage.value = 1
})
watch(
  extractArgs,
  () => {
    extracted.value = null
    extractError.value = ''
    refreshSelection()
  },
  { flush: 'sync' }
)
onBeforeUnmount(() => {
  disposed = true
})

async function pick(choose, apply) {
  if (busy.value || !ready()) return
  activity.value = 'choose'
  try {
    const value = await choose()
    if (!disposed && value) apply(value)
  } catch (failure) {
    if (!disposed) ElMessage.error(failure.message || '选择文件或目录失败')
  } finally {
    activity.value = ''
  }
}
const chooseDirectory = (model, key) =>
  pick(
    () => callApiRaw('system_pySelectDirDialog', model[key] || ''),
    (value) => {
      model[key] = value
    }
  )
const addFiles = () =>
  pick(
    () => selectInputFiles('file/archive', ['全部文件 (*.*)']),
    (files) => {
      archive.items = mergeFileQueue(
        archive.items,
        files.map((file) => ({ ...file, type: 'file' }))
      )
    }
  )
const addFolder = () =>
  pick(
    () => callApiRaw('system_pySelectDirDialog', archive.baseDir || archive.outputDir),
    (path) => {
      archive.items = mergeFileQueue(archive.items, [{ path, type: 'folder' }])
    }
  )
const chooseArchive = () =>
  pick(
    () => selectInputFiles('file/archive/extract', ['压缩文件 (*.zip;*.7z)']),
    (files) => {
      if (files.length > 1) return ElMessage.warning('每次只能查看一份压缩包，请重新选择')
      if (files.length) {
        extract.archiveFile = files[0]
        extract.password = ''
      }
    }
  )
function removeItem(index) {
  archive.items.splice((queuePage.value - 1) * pageSize + index, 1)
}
async function compress(dryRun) {
  if (busy.value || !ready()) return
  if (!archive.items.length) return ElMessage.warning('请先添加文件或文件夹')
  if (archive.baseDir && !archive.outputDir) return ElMessage.warning('保留目录结构时请指定输出目录')
  if (archive.format === '7z' && archive.encryptNames && !archive.password) return ElMessage.warning('隐藏文件名需要填写 7Z 密码')
  const original = packArgs.value
  const args = { ...original, dryRun }
  if (!dryRun && packed.value?.dryRun) {
    args.archiveName = packed.value.archiveName
    args.fingerprint = packed.value.fingerprint
  }
  activity.value = dryRun ? 'reviewPack' : 'pack'
  packError.value = ''
  if (dryRun || !packed.value?.dryRun) packed.value = null
  try {
    const response = dryRun ? await callApi('file_compress', args) : await callTaskApi('file_compress', args, archive.items)
    if (disposed || original !== packArgs.value) return
    if (!response.ok) {
      packError.value = response.message || '压缩失败'
      return
    }
    entryPage.value = 1
    entryFilter.value = ''
    packed.value = response.data
    if (!dryRun) ElMessage.success('压缩完成')
  } catch (failure) {
    if (!disposed && original === packArgs.value) packError.value = failure.message || '压缩失败'
  } finally {
    activity.value = ''
  }
}
async function unpack(dryRun) {
  if (busy.value || !ready()) return
  if (!extractArgs.value.archiveFile) return ElMessage.warning('请选择压缩包')
  if (!dryRun && needsPreview.value) return ElMessage.warning('请重新查看包内文件并核对勾选项')
  const original = extractArgs.value
  const args = { ...original, dryRun }
  if (!dryRun && extracted.value?.dryRun) {
    if (!selected.value.size) return ElMessage.warning('请勾选要解压的文件')
    args.review = { selected: extractRows.value.filter((row) => row.fingerprint && selected.value.has(row.index)).map((row) => [row.index, row.fingerprint]) }
  }
  activity.value = dryRun ? 'reviewExtract' : 'extract'
  extractError.value = ''
  beginRequest(dryRun)
  extracted.value = null
  try {
    const response = dryRun ? await callApi('file_decompress', args) : await callTaskApi('file_decompress', args, [extract.archiveFile])
    if (disposed || original !== extractArgs.value) return
    if (!response.ok) extractError.value = response.message || '解压失败'
    if (!response.data) return
    extracted.value = response.data
    refreshSelection(response.data)
    if (response.ok && !dryRun) ElMessage[response.data.partial ? 'warning' : 'success'](response.message || '解压完成')
  } catch (failure) {
    if (!disposed && original === extractArgs.value) extractError.value = failure.message || '解压失败'
  } finally {
    activity.value = ''
  }
}
</script>

<template>
  <section class="panel archive-panel">
    <header>
      <h4>压缩与解压</h4>
      <p>支持 ZIP 和 7Z。可先核对包内路径再打包，解压时也可以只提取勾选的文件。</p>
    </header>
    <div class="archive-grid">
      <div class="archive-card">
        <h5>压缩打包</h5>
        <div class="field-row">
          <el-button size="small" :disabled="busy" @click="addFiles">{{ incomingRouteId === 'file/archive' ? '接收文件' : '添加文件' }}</el-button>
          <el-button size="small" :disabled="busy" @click="addFolder">添加文件夹</el-button>
          <el-button v-if="archive.items.length" text size="small" :disabled="busy" @click="archive.items = []">清空列表（{{ archive.items.length }}）</el-button>
        </div>
        <el-table v-if="archive.items.length" :data="queue" size="small" max-height="240" border>
          <el-table-column label="名称" min-width="150">
            <template #default="{ row }"
              ><span class="path" :title="filePath(row)">{{ filename(row) }}</span></template
            >
          </el-table-column>
          <el-table-column label="类型" width="79">
            <template #default="{ row }">{{ row.type === 'folder' ? '文件夹' : '文件' }}</template>
          </el-table-column>
          <el-table-column label="操作" width="70">
            <template #default="scope"><el-button link type="danger" :disabled="busy" @click="removeItem(scope.$index)">移除</el-button></template>
          </el-table-column>
        </el-table>
        <p v-else class="note">添加的文件与文件夹会显示在这里，自动跳过 PPX 回收站和历史目录。</p>
        <el-pagination v-if="archive.items.length > pageSize" v-model:current-page="queuePage" small :page-size="pageSize" :total="archive.items.length" :pager-count="5" layout="total, prev, pager, next" />
        <el-form :model="archive" label-width="106px" :disabled="busy" @submit.prevent>
          <el-form-item label="保留目录结构">
            <div class="field-row">
              <el-input v-model="archive.baseDir" :title="archive.baseDir" placeholder="可选，选择共同根目录" readonly />
              <el-button @click="chooseDirectory(archive, 'baseDir')">选择根目录</el-button>
              <el-button v-if="archive.baseDir" text @click="archive.baseDir = ''">清除</el-button>
            </div>
            <small>选择后按相对路径打包，避免不同目录中的同名文件冲突。</small>
          </el-form-item>
          <el-form-item label="格式">
            <el-radio-group v-model="archive.format">
              <el-radio-button value="zip">ZIP</el-radio-button>
              <el-radio-button value="7z">7Z</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item v-if="archive.format === 'zip'" label="压缩级别">
            <el-select v-model="archive.zipLevel">
              <el-option value="store" label="仅打包，不压缩" />
              <el-option value="fast" label="快速" />
              <el-option value="normal" label="标准" />
              <el-option value="max" label="最大压缩" />
            </el-select>
          </el-form-item>
          <el-form-item v-else label="密码">
            <el-input v-model="archive.password" type="password" autocomplete="new-password" show-password placeholder="留空不加密" />
            <el-checkbox v-model="archive.encryptNames">同时隐藏文件名</el-checkbox>
          </el-form-item>
          <el-form-item label="文件名">
            <el-input v-model="archive.archiveName" placeholder="留空按当前时间命名" clearable />
          </el-form-item>
          <el-form-item label="输出目录">
            <div class="field-row">
              <el-input v-model="archive.outputDir" :title="archive.outputDir" :placeholder="archive.baseDir ? '请选择输出目录' : '留空使用第一项所在目录'" readonly />
              <el-button @click="chooseDirectory(archive, 'outputDir')">目录</el-button>
              <el-button v-if="archive.outputDir" text @click="archive.outputDir = ''">清除</el-button>
            </div>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" plain :loading="activity === 'reviewPack'" :disabled="!archive.items.length" @click="compress(true)">预览包内路径</el-button>
            <el-button type="primary" :loading="activity === 'pack'" :disabled="!archive.items.length" @click="compress(false)">开始压缩</el-button>
          </el-form-item>
        </el-form>
        <el-alert v-if="packError" :title="packError" type="error" :closable="false" show-icon />
        <template v-if="packed">
          <p class="summary">
            {{ packed.fileCount }} 份文件 · {{ packed.folderCount }} 个空目录 · 原始 {{ packed.sourceSizeText }}<template v-if="packed.file"> · 压缩后 {{ packed.sizeText }}</template>
          </p>
          <p v-if="packed.skippedInternal" class="note">已排除 {{ packed.skippedInternal }} 个回收、历史或任务临时项</p>
          <template v-if="packed.dryRun">
            <p class="note">预计生成 {{ packed.plannedPath }}</p>
            <el-input v-model="entryFilter" placeholder="筛选包内路径，仅影响显示" clearable size="small" />
            <el-table :data="memberPage" border size="small" max-height="250" empty-text="没有匹配条目">
              <el-table-column label="包内相对路径" prop="name" show-overflow-tooltip />
              <el-table-column label="原始大小" width="98">
                <template #default="{ row }">{{ row.directory ? '空目录' : readableSize(row.size) }}</template>
              </el-table-column>
            </el-table>
            <el-pagination v-if="members.length > pageSize" v-model:current-page="entryPage" :page-size="pageSize" :pager-count="5" :total="members.length" layout="total, prev, pager, next" small />
          </template>
          <template v-else>
            <button class="open-file" type="button" :title="packed.file" @click="openPath(packed.file)">{{ packed.file }}</button>
            <ResultActions v-if="packed.outputAssets?.length" :assets="packed.outputAssets" :source-task-id="packed.taskId || ''" />
          </template>
        </template>
      </div>
      <div class="archive-card">
        <h5>解压缩</h5>
        <el-form :model="extract" label-width="95px" :disabled="busy" @submit.prevent>
          <el-form-item label="压缩包">
            <div class="field-row">
              <el-input :model-value="filePath(extract.archiveFile)" :title="filePath(extract.archiveFile)" placeholder="选择 ZIP 或 7Z" readonly />
              <el-button :type="incomingArchive ? 'primary' : 'default'" @click="chooseArchive">{{ incomingArchive ? '接收压缩包' : '选择' }}</el-button>
            </div>
          </el-form-item>
          <el-form-item label="输出目录">
            <div class="field-row">
              <el-input v-model="extract.targetDir" :title="extract.targetDir" placeholder="默认在同级目录创建 extract" readonly />
              <el-button @click="chooseDirectory(extract, 'targetDir')">目录</el-button>
              <el-button v-if="extract.targetDir" text @click="extract.targetDir = ''">清除</el-button>
            </div>
          </el-form-item>
          <el-form-item label="密码">
            <el-input v-model="extract.password" type="password" show-password autocomplete="off" placeholder="压缩包加密时填写" />
          </el-form-item>
          <el-form-item label="遇到同名">
            <el-radio-group v-model="extract.conflictPolicy">
              <el-radio-button value="rename">保留两份，自动编号</el-radio-button>
              <el-radio-button value="skip">跳过</el-radio-button>
            </el-radio-group>
          </el-form-item>
          <el-form-item>
            <el-button type="primary" plain :disabled="!extract.archiveFile" :loading="activity === 'reviewExtract'" @click="unpack(true)">{{ needsPreview ? '重新查看包内文件' : '查看包内文件' }}</el-button>
            <el-button type="primary" :disabled="!extract.archiveFile || needsPreview || (extracted?.dryRun && !selected.size)" :loading="activity === 'extract'" @click="unpack(false)">{{ extracted?.dryRun ? '解压所选（' + selected.size + '）' : '开始解压' }}</el-button>
          </el-form-item>
        </el-form>
        <p v-if="needsPreview" class="note">再次解压前请重新核对包内文件。上次有失败项时，只会预选仍可处理的失败文件。</p>
        <p v-else class="note">直接解压会处理整个压缩包。查看包内文件后，只解压勾选项，保留其目录结构。</p>
        <el-alert v-if="extractError" :title="extractError" type="error" :closable="false" show-icon />
        <template v-if="extracted">
          <div v-if="!extracted.dryRun" class="field-row">
            <el-button v-if="extracted.files?.length || extracted.folders?.length" text type="primary" @click="openPath(extracted.outputDir)">打开解压目录</el-button>
            <ResultActions v-if="extracted.outputAssets?.length" :assets="extracted.outputAssets" :source-task-id="extracted.taskId || ''" />
          </div>
          <FileReview v-model:selected="selected" :rows="extractRows" :previewing="extracted.dryRun" :disabled="busy" :allow-open="!extracted.dryRun" source-label="包内文件" target-label="解压位置" />
        </template>
      </div>
    </div>
  </section>
</template>

<style scoped>
.archive-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 510px), 1fr));
  align-items: start;
  gap: 16px;
}
.archive-card {
  min-width: 0;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  padding: 16px;
}
.archive-card h5 {
  margin: 0 0 12px;
  color: var(--ppx-text-primary);
  font-size: 15px;
}
.archive-card .field-row {
  flex-wrap: wrap;
  min-width: 0;
  gap: 6px 10px;
}
.archive-card .field-row > .el-input {
  flex: 1 1 150px;
  min-width: 100px;
}
.archive-card .field-row :deep(.el-button) {
  margin-left: 0;
}
.archive-card :deep(.el-form),
.archive-card :deep(.el-table),
.archive-card :deep(.el-pagination) {
  margin-top: 12px;
}
.archive-card :deep(.el-pagination) {
  flex-wrap: wrap;
}
.note,
.archive-card small {
  display: block;
  color: var(--ppx-text-muted);
  line-height: 1.6;
  font-size: 12px;
  margin-top: 6px;
  overflow-wrap: anywhere;
}
.path {
  display: block;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
.summary {
  font-size: 13px;
  font-weight: 600;
}
.open-file {
  display: block;
  color: var(--el-color-primary);
  padding: 0;
  margin: 0 0 10px;
  font-size: 13px;
  border: 0;
  background: none;
  text-align: left;
  overflow-wrap: anywhere;
  cursor: pointer;
}
.open-file:hover {
  text-decoration: underline;
}
</style>
