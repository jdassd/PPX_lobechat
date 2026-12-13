import { computed, onMounted, onScopeDispose, shallowReactive, watch } from 'vue'

// Panel scopes and the longer-lived OCR sessions both register a boolean.
// No file names or draft contents are sent over the desktop bridge.
const changed = shallowReactive(new Set())

export function trackUnsavedChanges(source) {
  const id = Symbol()
  watch(
    source,
    (dirty) => {
      if (dirty) changed.add(id)
      else changed.delete(id)
    },
    { immediate: true }
  )
  onScopeDispose(() => changed.delete(id))
}

export function useExitNotice() {
  const needsNotice = computed(() => changed.size > 0)
  let pending = Promise.resolve()
  const sync = () => {
    const api = window.pywebview?.api
    if (typeof api?.system_setEditing !== 'function') return pending
    // Serialize updates so that a slow reply cannot clear a newer edit.
    pending = pending.then(() => api.system_setEditing(needsNotice.value)).catch(() => {})
    return pending
  }
  watch(needsNotice, sync)
  onMounted(() => {
    window.addEventListener('pywebviewready', sync, { once: true })
    sync()
  })
  onScopeDispose(() => window.removeEventListener('pywebviewready', sync))
  return sync
}
