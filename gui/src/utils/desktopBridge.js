// 轮询兜底间隔（毫秒）与默认超时（毫秒）
const POLL_INTERVAL = 50
const DEFAULT_TIMEOUT = 15000
/**
 * 当前是否处于 pywebview 桌面环境。
 * @returns {boolean}
 */
export function isPyEnv() {
  return typeof window !== 'undefined' && !!window.pywebview
}

/**
 * window.pywebview.api 是否已就绪（同步判断，不等待）。
 * @returns {boolean}
 */
export function hasPyApi() {
  return typeof window !== 'undefined' && !!(window.pywebview && window.pywebview.api)
}

/**
 * 等待 window.pywebview.api 就绪。
 * 策略：若已就绪立即 resolve；否则同时监听 `pywebviewready` 事件 + 轮询兜底 + 超时保护。
 *
 * @param {number} [timeout=DEFAULT_TIMEOUT] 超时时间（毫秒）
 * @returns {Promise<true>} 就绪时 resolve(true)；非桌面环境或超时则 reject(Error)
 */
export function whenPyReady(timeout = DEFAULT_TIMEOUT) {
  // 已就绪：直接返回
  if (hasPyApi()) {
    return Promise.resolve(true)
  }

  // 非浏览器/非桌面环境：无法就绪
  if (typeof window === 'undefined') {
    return Promise.reject(new Error('当前不在桌面客户端环境中'))
  }

  return new Promise((resolve, reject) => {
    let settled = false
    let timer = null
    let poller = null

    const cleanup = () => {
      window.removeEventListener('pywebviewready', onReady)
      if (timer) clearTimeout(timer)
      if (poller) clearInterval(poller)
    }

    const done = () => {
      if (settled) return
      settled = true
      cleanup()
      resolve(true)
    }

    const fail = (message) => {
      if (settled) return
      settled = true
      cleanup()
      reject(new Error(message))
    }

    const onReady = () => {
      // pywebviewready 触发后 api 仍可能稍晚注入，做一次确认
      if (hasPyApi()) {
        done()
      }
    }

    // 监听就绪事件
    window.addEventListener('pywebviewready', onReady)

    // 轮询兜底（事件可能在监听前已触发）
    poller = setInterval(() => {
      if (hasPyApi()) done()
    }, POLL_INTERVAL)

    // 超时保护
    timer = setTimeout(() => {
      if (hasPyApi()) {
        done()
      } else if (isPyEnv()) {
        fail('桌面客户端 API 初始化超时')
      } else {
        fail('当前不在桌面客户端环境中，该功能仅在桌面客户端可用')
      }
    }, timeout)
  })
}
