import { ElMessage } from 'element-plus'
import { watch } from 'vue'
import { toFileObjects, workspaceFeatures, workspaceTool } from './workspace'

const absolute = (path) => typeof path === 'string' && /^(?:[a-z]:[\\/]|\/|\\\\)/i.test(path) && !/[\0\r\n]/.test(path)
let sequence = 0
let lastDrop = Promise.resolve()

// Prevent a drop outside an enabled queue from navigating the desktop window.
if (typeof window !== 'undefined') {
  window.addEventListener('drop', (event) => {
    if (event.dataTransfer?.files?.length) event.preventDefault()
  })
}

function waitForPaths(requestId, prepare, files) {
  return new Promise((resolve) => {
    let finished = false
    const finish = (paths) => {
      if (finished) return
      finished = true
      window.removeEventListener('ppx-file-paths', receive)
      window.clearTimeout(timer)
      resolve(Array.isArray(paths) ? paths : [])
    }
    const receive = ({ detail }) => {
      if (detail?.id === requestId) finish(detail.paths)
    }
    const timer = window.setTimeout(() => finish([]), 6000)
    window.addEventListener('ppx-file-paths', receive)
    if (!prepare) return
    const metadata = files.map(({ name, size, lastModified }) => ({ name, size, lastModified }))
    Promise.resolve()
      .then(() => prepare(requestId, metadata))
      .then((ready) => {
        if (finished) return
        if (!ready) return finish([])
        window.chrome.webview.postMessageWithAdditionalObjects('FilesDropped', files)
      })
      .catch(() => finish([]))
  })
}

function nativePaths(event, files, active) {
  const requestId = 'ppx-' + Date.now() + '-' + ++sequence
  const prepare = window.pywebview.api?.ppx_prepare_file_drop
  if (typeof prepare !== 'function') {
    if (['edgechromium', 'mshtml', 'cef'].includes(window.pywebview.platform)) return []
    // Other backends receive the event id as it bubbles to the DOM bridge.
    event.ppxDropId = requestId
    return waitForPaths(requestId)
  }
  if (typeof window.chrome?.webview?.postMessageWithAdditionalObjects !== 'function') return []
  // WebView2 delivers ordered File objects, but FilesDropped contains no id.
  // Keep a single request in flight and retain the File objects before awaiting.
  const pending = lastDrop.then(() => (active() ? waitForPaths(requestId, prepare, files) : [])).catch(() => [])
  lastDrop = pending.then(() => undefined)
  return pending
}

export async function droppedFiles(event, isCurrent = () => true) {
  const files = Array.from(event.dataTransfer?.files || [])
  if (!files.length) return []
  const zone = event.currentTarget
  let expired = false
  const active = () => !expired && (!zone || zone.isConnected) && isCurrent()
  const stop = watch(
    [workspaceTool, () => workspaceFeatures[workspaceTool.value]],
    () => {
      expired = true
    },
    { flush: 'sync' }
  )
  try {
    const paths = window.pywebview ? await nativePaths(event, files, active) : files.map((file) => file.path || file.pywebviewFullPath)
    if (!active()) return []
    const valid = files.flatMap((file, index) => {
      const path = paths.length === files.length ? paths[index] : null
      return absolute(path) && path.split(/[\\/]/).pop() === file.name ? [path] : []
    })
    if (!valid.length) ElMessage.warning('无法确认拖入文件的本地路径，请使用“选择文件”。不支持拖入目录。')
    else if (valid.length < files.length) ElMessage.warning('已跳过 ' + (files.length - valid.length) + ' 个目录或无法确认路径的文件，请使用“选择文件”补充。')
    return toFileObjects(valid)
  } finally {
    stop()
  }
}
