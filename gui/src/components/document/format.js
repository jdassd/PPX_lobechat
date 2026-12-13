import { ElMessage } from 'element-plus'
import { callApiRaw, normalizeResult } from '@/utils/pyapi'

export function formatBytes(value) {
  const bytes = Number(value || 0)
  if (bytes < 1024) return bytes + ' B'
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + ' KB'
  if (bytes < 1024 ** 3) return (bytes / 1024 ** 2).toFixed(1) + ' MB'
  return (bytes / 1024 ** 3).toFixed(1) + ' GB'
}

export const lastModified = (seconds) => (seconds ? new Date(seconds * 1000).toLocaleString() : '尚未建立')

export function confidenceLabel(score, threshold = 0) {
  const value = Math.round(score * 10000) / 100
  const limit = Math.round(threshold * 10000) / 100
  // A rounded-up score must not appear to have cleared the review threshold.
  if (score < threshold && value >= limit) return limit ? '低于 ' + limit + '%' : '低于阈值'
  return value + '%'
}

export async function openLocal(path) {
  if (!path) return
  try {
    const res = normalizeResult(await callApiRaw('system_pyOpenFile', path))
    if (!res.ok) throw new Error(res.message)
  } catch (error) {
    ElMessage.error(error?.message || '无法打开本地文件')
  }
}

export const locationLabel = (location) => {
  if (location.page) return '第 ' + location.page + ' 页' + (location.ocr ? ' · OCR' : '')
  if (location.sheetTitle) return location.sheet + ' · 表名'
  if (location.sheet) return location.sheet + ' · ' + (location.cell || '第 ' + location.row + ' 行')
  if (location.paragraph) return (location.area || '正文') + ' 第 ' + location.paragraph + ' 段'
  return '第 ' + location.line + ' 行'
}
