import { onMounted, onBeforeUnmount } from 'vue'
import { ElMessage } from 'element-plus'
import { initialConversionFiles, mergeFileQueue, pendingLaunchFiles, toFileObjects } from '@/utils/workspace'
import { planResultHandoff } from '@/utils/resultRouting.mjs'

// Files from a second launch belong on the home list. Never interrupt a
// running job, an open dialog or unsaved work by changing the current tool.
export function useLaunchFiles(canOpenConversion, go) {
  let disposed = false
  let receiving = false
  let accepted = ''
  let warned = false

  function enqueue({ files: paths, initial, skippedCount }) {
    if (skippedCount) ElMessage.warning('已跳过 ' + skippedCount + ' 个无法读取、重复或非文件的路径')
    if (!Array.isArray(paths) || !paths.length) return
    const files = toFileObjects(paths)
    if (initial && !pendingLaunchFiles.value.length && canOpenConversion() && planResultHandoff(files, 'conversion/universal').acceptedCount === files.length) {
      initialConversionFiles.value = files
      go({ tool: 'conversion', feature: 'universal' })
      return
    }
    const previous = pendingLaunchFiles.value
    const next = mergeFileQueue(previous, files)
    pendingLaunchFiles.value = next
    if (!initial || previous.length) ElMessage.info(next.length === previous.length ? '打开的文件已在首页清单中' : '已向首页清单添加 ' + (next.length - previous.length) + ' 个文件')
  }

  const receive = async () => {
    const api = window.pywebview?.api
    if (disposed || receiving || !api?.system_receiveLaunch) return
    receiving = true
    try {
      while (!disposed) {
        const request = await api.system_receiveLaunch(accepted)
        if (disposed || !request?.id || request.id === accepted) break
        enqueue(request)
        accepted = request.id
        warned = false
      }
    } catch {
      if (!warned && !disposed) ElMessage.warning('暂时无法接收打开的文件，将自动重试')
      warned = true
    } finally {
      receiving = false
    }
  }

  onMounted(() => {
    window.addEventListener('ppx-open-files', receive)
    if (window.pywebview?.api) receive()
    else window.addEventListener('pywebviewready', receive, { once: true })
  })
  onBeforeUnmount(() => {
    disposed = true
    window.removeEventListener('ppx-open-files', receive)
    window.removeEventListener('pywebviewready', receive)
  })
}
