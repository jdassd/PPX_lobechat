/**
 * pyapi.js —— 统一的 pywebview 调用封装层
 *
 * 背景：
 *   - 前端通过 window.pywebview.api.<method>(...) 调用 Python 后端。
 *   - 后端返回格式不统一：
 *       · 大多数模块返回 { code: 0, msg: '...', ...data }（code === 0 表示成功）
 *       · system 等模块返回 { success: true, message: '...', ...data }（success === true 表示成功）
 *   - pywebview 就绪时机不确定（需等待 `pywebviewready` 事件）。
 *
 * 本模块对外提供：
 *   1) isPyEnv()       —— 当前是否处于 pywebview 桌面环境（window.pywebview 是否存在）。
 *   2) hasPyApi()      —— window.pywebview.api 是否已注入（同步、即时判断）。
 *   3) whenPyReady()   —— 等待 window.pywebview.api 就绪，返回 Promise<true>，超时/非桌面环境则 reject。
 *   4) callApi()       —— 等就绪 → 调用后端方法 → 归一化返回。
 *   5) callApiRaw()    —— 等就绪 → 调用后端方法 → 返回后端原始结果（不做归一化），用于特殊场景。
 *   6) normalizeResult() —— 将后端原始返回归一化为 { ok, message, data }。
 *
 * 归一化约定（callApi 的返回值）：
 *   {
 *     ok: boolean,      // code === 0 || success === true 时为 true
 *     message: string,  // 优先取 msg，其次 message，否则 ''
 *     data: any         // 后端原始返回（保留全部字段，调用方可继续读取 res.data.xxx）
 *   }
 *
 * 错误处理约定：
 *   callApi **不会 throw 业务失败**（后端返回 ok:false 时仍返回 { ok:false, ... }），
 *   仅在以下"环境/调用层"异常时 **throw Error（带 message）**：
 *     · 非桌面环境（window.pywebview 不存在）或就绪超时；
 *     · 指定的 method 在 api 上不存在；
 *     · 后端方法执行抛出异常（网络/序列化/Python 端异常）。
 *   这样调用方可用一次 try/catch 统一捕获"调不通"的情况，
 *   而用 res.ok 判断"调通了但业务失败"，与既有组件逻辑等价。
 */

import { beginApiTask, isTaskMethod, settleApiTask, observeTask, hydrateBackendTasks } from './taskCenter'
import { consumeIncomingFiles } from './workspace'
import { getInputOrigins } from './inputOrigins.mjs'
import { allowsMultipleFiles } from './resultRouting.mjs'

import { whenPyReady } from './desktopBridge'
export { hasPyApi, isPyEnv, whenPyReady } from './desktopBridge'

/**
 * 将后端原始返回归一化为 { ok, message, data }。
 * 同时兼容 { code, msg, ... } 与 { success, message, ... } 两种格式。
 *
 * @param {any} res 后端原始返回
 * @returns {{ ok: boolean, message: string, data: any }}
 */
export function normalizeResult(res) {
  // 后端未返回有效对象时，视为失败但不阻断调用方
  if (res === null || res === undefined || typeof res !== 'object') {
    return { ok: false, message: '', data: res }
  }
  const ok = res.code === 0 || res.success === true
  // 文案优先级：msg（多数模块） > message（system 等模块）
  const message = res.msg !== undefined && res.msg !== null ? res.msg : res.message !== undefined && res.message !== null ? res.message : ''
  return { ok, message, data: res }
}

/**
 * 调用后端方法并归一化返回。
 *
 * @param {string} method 后端方法名（window.pywebview.api 上的方法）
 * @param  {...any} args  传给后端方法的参数
 * @returns {Promise<{ ok: boolean, message: string, data: any }>}
 * @throws {Error} 非桌面环境/就绪超时/方法不存在/后端执行异常 时抛出（带 message）
 */
export async function callApi(method, ...args) {
  return invokeApi(method, args)
}

/** Submit an operation with the file objects actually used by its primary input.
 * Origins travel as task metadata and never enter the operation's arguments.
 */
export async function callTaskApi(method, options, inputAssets = []) {
  return invokeApi(method, [options], getInputOrigins(inputAssets))
}

/** Give a long-running tool its own queue id for cancellation, even while waiting. */
export function callObservedTaskApi(method, options, onSubmitted) {
  return invokeApi(method, [options], [], onSubmitted)
}

async function invokeApi(method, args, inputOrigins = [], onSubmitted) {
  let taskId = null
  try {
    await whenPyReady()
    const api = window.pywebview.api
    if (typeof api[method] !== 'function') {
      throw new Error(`当前客户端缺少能力：${method}`)
    }
    const previewOnly = args[0]?.dryRun || ['file_search', 'excel_column_profile'].includes(method) || (method === 'ocr_table' && args[0]?.saveFile === false) || (method === 'seal_generate' && args[0]?.mode !== 'export')
    const shouldQueue = isTaskMethod(method) && !previewOnly && typeof api.task_submit === 'function' && typeof api.task_get === 'function'
    if (shouldQueue) {
      const submitted = normalizeResult(await api.task_submit({ method, args, inputOrigins }))
      if (!submitted.ok) return submitted
      taskId = submitted.data.taskId
      onSubmitted?.(taskId)
      if (submitted.data.task) hydrateBackendTasks([submitted.data.task])
      else beginApiTask(method, args, taskId)
      const task = await observeTask(taskId)
      // Direct tool results and the task centre must carry the same confirmed
      // origin. Enrich a shallow copy, never the observer's stored snapshot.
      const data = task.result && typeof task.result === 'object' ? { ...task.result, taskId } : { code: -1, msg: task.message || '任务未返回结果', taskId }
      const outputs = data.outputAssets?.length ? data.outputAssets : task.outputs
      if (Array.isArray(outputs)) data.outputAssets = outputs.map((asset) => (typeof asset === 'string' ? { path: asset, kind: 'file', sourceTaskId: taskId } : { ...asset, sourceTaskId: taskId }))
      if (method === 'format_center_convert' && !data.itemResults?.length && task.itemResults?.length) data.itemResults = task.itemResults
      if (task.status === 'canceled' || task.status === 'interrupted') {
        return { ok: false, message: task.message || '任务已取消', data }
      }
      return normalizeResult(data)
    }
    taskId = previewOnly ? null : beginApiTask(method, args)
    // 未进入队列的方法仍按原调用方式同步执行。
    const res = normalizeResult(await api[method](...args))
    settleApiTask(taskId, res)
    return res
  } catch (error) {
    if (!window.pywebview?.api?.task_submit) settleApiTask(taskId, null, error)
    throw error
  }
}

/**
 * 调用后端方法，返回后端原始结果（不做归一化）。
 * 用于：返回值非 {code}/{success} 约定结构的方法（如文件对话框返回数组、字符串、布尔等）。
 *
 * @param {string} method 后端方法名
 * @param  {...any} args  传给后端方法的参数
 * @returns {Promise<any>} 后端原始返回
 * @throws {Error} 非桌面环境/就绪超时/方法不存在 时抛出（带 message）
 */
export async function callApiRaw(method, ...args) {
  await whenPyReady()
  const api = window.pywebview.api
  if (typeof api[method] !== 'function') {
    throw new Error(`当前客户端缺少能力：${method}`)
  }
  return api[method](...args)
}

/**
 * Primary file inputs opt in to a result handoff.  Auxiliary dialogs must keep
 * using callApiRaw so watermark/source/output pickers never consume a handoff.
 */
export async function selectInputFiles(routeId, fileTypes, directory = '') {
  const incoming = consumeIncomingFiles(routeId)
  if (incoming.length) return incoming
  return callApiRaw('system_pyCreateFileDialog', fileTypes, directory, allowsMultipleFiles(routeId))
}
