import { whenPyReady } from './desktopBridge'
import { preferenceValue } from './parameters'

// Earlier backups mixed browser task history with interface settings. The
// backend imports that history into the staged database only when requested.
export function isPreferenceKey(key) {
  return Boolean(key?.startsWith('ppx-') && !/^ppx-v\d+-tasks$/.test(key) && key !== 'ppx-task-migration-v1')
}

// Read preferences before importing the workspace. Its stores read localStorage
// as modules load, so applying a restore from App.onMounted would be too late.
function writePreferences(state) {
  const originals = new Map()
  try {
    for (const [key, value] of Object.entries(state)) {
      if (!isPreferenceKey(key) || typeof value !== 'string') continue
      const sanitized = preferenceValue(key, value)
      if (sanitized === null) continue
      originals.set(key, localStorage.getItem(key))
      localStorage.setItem(key, sanitized)
    }
  } catch (error) {
    for (const [key, value] of Array.from(originals).reverse()) {
      if (value === null) localStorage.removeItem(key)
      else localStorage.setItem(key, value)
    }
    throw error
  }
}

export async function applyRestoredPreferences() {
  if (new URLSearchParams(window.location.search).get('restorePreferences') !== '1') return ''
  try {
    await whenPyReady()
    const api = window.pywebview.api
    const result = await api.maintenance_restore_preferences()
    if (result?.code !== 0) throw new Error(result?.msg)
    if (!result.revision) return ''
    writePreferences(result.frontendState || {})
    const ack = await api.maintenance_restore_preferences({ acknowledge: result.revision })
    if (ack?.code !== 0) return '界面偏好已写入，但恢复记录未清除，下次启动会重试。'
  } catch {
    return '界面偏好未能恢复。请在「设置与维护」查看状态，下次启动会重试。'
  }
  return ''
}
