// Shared PDF commands. Read-only page previews bypass task history and operation logs.
import { ElMessage } from 'element-plus'
import { callTaskApi, callApiRaw, hasPyApi, normalizeResult, selectInputFiles } from '@/utils/pyapi'
import { TASK_METHODS } from '@/utils/taskCenter'

/**
 * 创建共享的 PDF 调用层。
 * @param {{ loading: boolean, logs: Array }} shared 壳层创建的共享响应式对象
 */
export function usePdfApi(shared) {
  const ensurePyReady = () => {
    if (!hasPyApi()) {
      ElMessage.warning('该功能需在桌面客户端中使用')
      return false
    }
    return true
  }

  const pushLog = (type, message, action, detail) => {
    shared.logs.unshift({
      id: Date.now() + Math.random(),
      type,
      message,
      action: TASK_METHODS[action]?.[2] || action,
      detail: { output: detail?.output || detail?.outputDir || '' },
      time: new Date().toLocaleTimeString()
    })
    if (shared.logs.length > 8) {
      shared.logs.pop()
    }
  }

  const callApiDetailed = async (method, payload, inputAssets = []) => {
    if (!ensurePyReady() || shared.loading) return null
    if (!window.pywebview.api[method]) {
      ElMessage.error('当前客户端版本缺少 PDF 能力')
      return null
    }
    shared.loading = true
    try {
      const result = await callTaskApi(method, payload, inputAssets)
      if (payload.dryRun) return result
      if (result.ok) {
        const type = result.data?.partial ? 'warning' : 'success'
        ElMessage({ type, message: result.message || '操作成功' })
        pushLog(type, result.message || '操作成功', method, result.data)
        return result
      } else {
        const msg = result.message || '操作失败'
        ElMessage.error(msg)
        pushLog('warning', msg, method, result.data)
        return result
      }
    } catch (error) {
      ElMessage.error(error.message || '执行失败')
      pushLog('danger', error.message || '执行失败', method)
      return null
    } finally {
      shared.loading = false
    }
  }

  const openPath = async (path) => {
    if (!path || !ensurePyReady()) return
    try {
      const response = normalizeResult(await callApiRaw('system_pyOpenFile', path))
      if (!response.ok) ElMessage.error(response.message || '无法打开，请检查文件是否仍在原位置')
    } catch (error) {
      ElMessage.error(error.message || '打开文件失败')
    }
  }

  /**
   * 弹出 PDF 文件选择对话框，返回后端原始数组（未选择时返回空数组）。
   * @returns {Promise<Array>}
   */
  const pickPdf = async (routeId = '') => {
    if (!ensurePyReady()) return []
    const result = await selectInputFiles(routeId, ['PDF 文件 (*.pdf)'])
    return result && result.length ? result : []
  }

  /** Select one or more CAJ files, consuming only the declared incoming route. */
  const pickCaj = async (routeId = 'pdf/caj') => {
    if (!ensurePyReady()) return []
    const result = await selectInputFiles(routeId, ['CAJ 文件 (*.caj)'])
    return result && result.length ? result : []
  }

  /**
   * 弹出目录选择对话框，返回所选目录（取消则返回空字符串）。
   * @param {string} current 当前目录，作为对话框默认路径
   * @returns {Promise<string>}
   */
  const pickDir = async (current = '') => {
    if (!ensurePyReady()) return ''
    const dir = await callApiRaw('system_pySelectDirDialog', current || '')
    return dir || ''
  }

  return {
    ensurePyReady,
    callApiDetailed,
    openPath,
    pickPdf,
    pickCaj,
    pickDir
  }
}
