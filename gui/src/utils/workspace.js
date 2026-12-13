import { computed, effectScope, reactive, ref, watch } from 'vue'
import { planResultHandoff } from './resultRouting.mjs'
import { directionById } from './conversionDirections'
import { fileIdentity } from './inputOrigins.mjs'
import { applyConfiguration, safeConfiguration } from './parameters'
export { applyConfiguration, safeConfiguration } from './parameters'

export { fileIdentity } from './inputOrigins.mjs'

const drafts = new Map()
// Drafts survive panel unmounts. Store their persistence watchers in the same
// lifetime, rather than attaching them to the first mounted component.
const draftScope = effectScope(true)
const draftDefaults = new Map()
const pendingDrafts = new Map()
const draftGuards = new WeakMap()

// Keep protection on the live draft, outside serializable settings. A guard
// returns a message to block an external change, or nothing to allow it.
export function registerDraftGuard(draft, guard) {
  const guards = draftGuards.get(draft) || new Set()
  guards.add(guard)
  draftGuards.set(draft, guards)
  return () => guards.delete(guard)
}

export function assertDraftWritable(draft, action, options = {}, scope = '') {
  for (const guard of draftGuards.get(draft) || []) {
    const reason = guard({ action, options, scope })
    if (reason) throw new Error(reason)
  }
}

export const draftKeys = ref([])
export const incomingAssets = ref([])
export const pendingLaunchFiles = ref([])
export const initialConversionFiles = ref([])
export const pendingConversionDirection = ref(null)
export const incomingConversion = ref(null)
export const pendingWebResult = ref('')
export const pendingWorkflowId = ref('')
export const workspaceTool = ref('home')
export const workspaceFeatures = reactive({})
const incomingRoute = ref('')
export const incomingRouteId = computed(() => incomingRoute.value)
export const currentIncomingAssets = computed(() => (incomingRoute.value.split('/')[0] === workspaceTool.value ? incomingAssets.value : []))
export function clearIncomingFiles() {
  incomingAssets.value = []
  incomingRoute.value = ''
  incomingConversion.value = null
}
export function mergeFileQueue(current, incoming) {
  const identityOf = (file) => fileIdentity(typeof file === 'string' ? file : file?.path)
  const positions = new Map(current.map((file, index) => [identityOf(file), index]))
  const result = [...current]
  let changed = false
  for (const file of incoming) {
    const identity = identityOf(file)
    if (!identity) continue
    const index = positions.get(identity)
    if (index === undefined) {
      positions.set(identity, result.length)
      result.push(file)
      changed = true
      continue
    }
    // An explicitly reselected replacement must also lose the old origin
    // when the same path already exists in a destination draft.
    const existing = result[index]
    if (file?.detachOrigin) {
      if (typeof existing === 'string' || !existing?.detachOrigin || existing.origin) {
        const detached = typeof existing === 'string' ? { ...file, path: existing } : { ...existing }
        delete detached.origin
        result[index] = { ...detached, detachOrigin: true }
        changed = true
      }
      continue
    }
    const origin = file?.origin
    if (typeof origin?.sourceTaskId !== 'string' || !origin.sourceTaskId || typeof origin.sourceAssetPath !== 'string' || fileIdentity(origin.sourceAssetPath) !== identity) continue
    if (existing?.origin?.sourceTaskId === origin.sourceTaskId && fileIdentity(existing.origin.sourceAssetPath) === identity) continue
    const item = typeof existing === 'string' ? { ...file, path: existing } : { ...existing }
    delete item.detachOrigin
    result[index] = { ...item, origin: { ...origin } }
    changed = true
  }
  return changed ? result : current
}

export function consumeIncomingFiles(routeId) {
  // A handoff is intentionally consumed only by its declared primary input.
  // This prevents hidden/kept-alive panels and auxiliary pickers from stealing it.
  if (!routeId || routeId !== incomingRoute.value || routeId.split('/')[0] !== workspaceTool.value) return []
  const files = currentIncomingAssets.value.map((asset) => {
    const filename = asset.path.split(/[\\/]/).pop()
    return { path: asset.path, filename, ext: filename.includes('.') ? '.' + filename.split('.').pop() : '', dir: asset.path.slice(0, -filename.length), ...(asset.detachOrigin ? { detachOrigin: true } : asset.origin ? { origin: { ...asset.origin } } : {}) }
  })
  if (files.length) clearIncomingFiles()
  return files
}
const CONFIG_PREFIX = 'ppx-workspace-v1:'

// Recovery is an in-memory, one-shot replacement. Persisted preferences are
// never used for transporting input paths, Word content, or temporary secrets.
function applyRecovery(key, draft) {
  const pending = pendingDrafts.get(key)
  if (!pending) return
  pendingDrafts.delete(key)
  const defaults = JSON.parse(draftDefaults.get(key))
  Object.assign(draft, applyConfiguration(defaults, pending.options))
  pending.populate(draft)
}

export function restoreDraft(key, options, populate) {
  const draft = drafts.get(key)
  if (draft) assertDraftWritable(draft, 'restore', options)
  pendingDrafts.set(key, { options, populate })
  if (draft) applyRecovery(key, draft)
}

export function useDraft(key, defaults, legacyKey = '') {
  if (drafts.has(key)) return drafts.get(key)
  let saved = {}
  try {
    const savedJson = localStorage.getItem(CONFIG_PREFIX + key) ?? (legacyKey ? localStorage.getItem(CONFIG_PREFIX + legacyKey) : null)
    saved = JSON.parse(savedJson || '{}')
  } catch {
    /* A corrupt preference must not block a tool. */
  }
  draftDefaults.set(key, JSON.stringify(defaults))
  const draft = reactive(applyConfiguration({ ...defaults }, saved))
  applyRecovery(key, draft)
  drafts.set(key, draft)
  draftKeys.value = [...drafts.keys()]
  draftScope.run(() =>
    watch(
      () => JSON.stringify(safeConfiguration(draft)),
      (value) => {
        try {
          localStorage.setItem(CONFIG_PREFIX + key, value)
        } catch {
          /* The in-memory draft remains available. */
        }
      }
    )
  )
  return draft
}

export const getDraft = (key) => drafts.get(key)
export const draftsForTool = (tool) => computed(() => draftKeys.value.filter((key) => key.startsWith(`${tool}/`)))

export function toFileObjects(paths = []) {
  return paths.map((rawPath) => {
    const path = typeof rawPath === 'string' ? rawPath : rawPath?.path || ''
    const filename = path.split(/[\\/]/).pop() || path
    return {
      path,
      filename,
      ext: filename.includes('.') ? '.' + filename.split('.').pop() : '',
      dir: path.slice(0, Math.max(0, path.length - filename.length))
    }
  })
}

// Only one handoff is active. Files which have not yet been accepted go back
// to the home queue before another route replaces them.
export function returnIncomingToHome(next = []) {
  if (!incomingAssets.value.length) return
  const reused = new Set(next.map((file) => fileIdentity(file.path)))
  const previous = incomingAssets.value.filter((file) => !reused.has(fileIdentity(file.path)))
  const files = toFileObjects(previous).map((file, index) => {
    const origin = previous[index].origin
    return previous[index].detachOrigin ? { ...file, detachOrigin: true } : origin ? { ...file, origin: { ...origin } } : file
  })
  if (files.length) pendingLaunchFiles.value = mergeFileQueue(pendingLaunchFiles.value, files)
  clearIncomingFiles()
}

export function handoffAssets(assets, routeId, sourceTaskId = '', { allowPartialInput = false, direction = '' } = {}) {
  const plan = planResultHandoff(assets, routeId)
  if (!plan.acceptedCount || (!allowPartialInput && plan.acceptedCount < (plan.route.capability?.minimumAssets || 1))) return false
  const choice = directionById(direction)
  if (direction && (!choice || routeId !== 'conversion/universal' || !plan.route.sources.every((ext) => choice.sources.includes(ext)))) return false
  returnIncomingToHome(plan.assets)
  incomingAssets.value = plan.assets.map((asset) => {
    if (asset.detachOrigin || asset.replaced || asset.unverified) return { ...asset, detachOrigin: true, origin: undefined, sourceTaskId: '' }
    const id = sourceTaskId || asset.sourceTaskId
    return { ...asset, origin: id ? { sourceTaskId: id, sourceAssetPath: asset.path } : asset.origin }
  })
  incomingRoute.value = routeId
  incomingConversion.value = choice || null
  const [tool, feature = ''] = routeId.split('/')
  window.dispatchEvent(new CustomEvent('ppx-navigate', { detail: { tool, feature, direction, fromHandoff: true } }))
  return true
}
