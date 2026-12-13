import { onActivated, ref, watch } from 'vue'
import { workspaceFeatures, workspaceTool } from '@/utils/workspace'
import { pushRecent } from '@/utils/recent'

export function trackWorkspaceTab(tool, activeTab) {
  watch(
    activeTab,
    (name, previous) => {
      if (!name) return
      workspaceFeatures[tool] = name
      if (previous && workspaceTool.value === tool) pushRecent(tool, name)
    },
    { immediate: true }
  )
}

export function useInitialTab(tabs, source, fallback, tool = workspaceTool.value) {
  const names = tabs.map((tab) => (typeof tab === 'string' ? tab : tab.name))
  const activeTab = ref(fallback || names[0] || '')
  const receive = (value) => {
    if (value && names.includes(value)) activeTab.value = value
  }
  watch(source, receive, { immediate: true })
  // An out-in transition can finish after the tab request was already set.
  // A cached component then sees the same prop as on its previous visit.
  onActivated(() => receive(source()))
  trackWorkspaceTab(tool, activeTab)
  return activeTab
}
