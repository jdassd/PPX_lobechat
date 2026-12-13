import { callApi } from './pyapi'

// Keep the visible manifest fixed until the dialog is closed. A queue refresh
// may change the most recent task while the user is choosing a destination.
export function captureResults(assets, sourceTaskId) {
  return assets.map((raw) => {
    const asset = typeof raw === 'string' ? { path: raw, kind: 'file' } : raw || {}
    return { ...asset, sourceTaskId: sourceTaskId || asset.sourceTaskId || '' }
  })
}

export async function inspectResults(assets, sourceTaskId) {
  if (!sourceTaskId) return { assets, changed: new Set() }
  const paths = [...new Set(assets.filter((item) => item.kind !== 'directory' && typeof item.path === 'string' && item.path).map((item) => item.path))]
  const details = new Map()
  let retained = true
  for (let offset = 0; offset < paths.length; offset += 10000) {
    const response = await callApi('task_check_outputs', { id: sourceTaskId, paths: paths.slice(offset, offset + 10000) })
    if (!response.ok) throw new Error(response.message || '无法核对结果文件')
    if (!response.data.sourceAvailable) {
      retained = false
      break
    }
    for (const entry of response.data.files) details.set(entry.path, entry)
  }
  const changed = new Set()
  const next = assets.map((asset) => {
    if (!asset.path || asset.kind === 'directory') return asset
    const current = retained && details.get(asset.path)
    const unverified = !current || current.unverified
    const changedVersion = current?.exists && (asset.exists === false || (asset.size != null && asset.size !== current.size) || (asset.modified && asset.modified !== current.modified))
    const replaced = Boolean(changedVersion || current?.replaced || asset.replaced)
    if ((unverified && !asset.unverified) || (replaced && !asset.replaced) || changedVersion || (current && (asset.exists === false) !== (current.exists === false))) changed.add(asset.path)
    const nextAsset = { ...asset, ...current, reason: current?.reason || '', unverified: Boolean(unverified), replaced }
    if (replaced || unverified || asset.detachOrigin) {
      return { ...nextAsset, detachOrigin: true, sourceTaskId: '', origin: undefined }
    }
    return nextAsset
  })
  return { assets: next, changed }
}
