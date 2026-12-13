<script setup>
import { ref } from 'vue'
import ToolWorkspace from '@/components/shared/ToolWorkspace.vue'
import { useInitialTab } from '@/composables/useInitialTab'
import SearchPanel from './parts/SearchPanel.vue'
import ClassifyPanel from './parts/ClassifyPanel.vue'
import CopyPanel from './parts/CopyPanel.vue'
import DeletePanel from './parts/DeletePanel.vue'
import RecyclePanel from './parts/RecyclePanel.vue'
import RenamePanel from './parts/RenamePanel.vue'
import DedupPanel from './parts/DedupPanel.vue'
import ArchivePanel from './parts/ArchivePanel.vue'

const TABS = [
  { name: 'search', label: '文件搜索' },
  { name: 'classify', label: '自动分类' },
  { name: 'copy', label: '批量复制' },
  { name: 'delete', label: '批量删除' },
  { name: 'recycle', label: '回收与恢复' },
  { name: 'rename', label: '批量改名' },
  { name: 'dedup', label: '重复审查' },
  { name: 'archive', label: '压缩 / 解压' }
]

const props = defineProps({ initialTab: { type: String, default: '' } })
const activeTab = useInitialTab(TABS, () => props.initialTab, 'search')
const recyclePanel = ref(null)
const showRecycled = (batch) => {
  activeTab.value = 'recycle'
  recyclePanel.value?.showBatch(batch)
}
</script>

<template>
  <ToolWorkspace v-model="activeTab" :tabs="TABS" accent="#0c9c8f">
    <SearchPanel v-show="activeTab === 'search'" />
    <ClassifyPanel v-show="activeTab === 'classify'" />
    <CopyPanel v-show="activeTab === 'copy'" />
    <DeletePanel v-show="activeTab === 'delete'" @recycle="showRecycled" />
    <RecyclePanel v-show="activeTab === 'recycle'" ref="recyclePanel" />
    <RenamePanel v-show="activeTab === 'rename'" />
    <DedupPanel v-show="activeTab === 'dedup'" />
    <ArchivePanel v-show="activeTab === 'archive'" />
  </ToolWorkspace>
</template>

<style scoped>
/* 使用全局主题样式 */
</style>
