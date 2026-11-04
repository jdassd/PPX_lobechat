<template>
  <ToolWorkspace v-model="activeTab" :tabs="TABS" accent="#2b579a">
    <SplitPanel v-show="activeTab === 'split'" @switch-tab="activeTab = $event" />
    <CutPanel v-show="activeTab === 'cut'" @switch-tab="activeTab = $event" />
    <MergePanel v-show="activeTab === 'merge'" />
    <ReplacePanel v-show="activeTab === 'replace'" />

    <section v-if="shared.logs.length" class="log-panel">
      <header>
        <h4>最近操作</h4>
        <p>保留最近 8 条，便于定位输出目录</p>
      </header>
      <el-timeline>
        <el-timeline-item v-for="item in shared.logs" :key="item.id" :timestamp="item.time" :type="item.type" size="large">
          <div class="log-entry">
            <strong>{{ item.message }}</strong>
            <p class="log-sub">{{ item.action }}</p>
            <el-link v-if="item.detail?.output" type="primary" @click="openPath(item.detail.output)"> 打开输出 </el-link>
          </div>
        </el-timeline-item>
      </el-timeline>
    </section>
  </ToolWorkspace>
</template>

<script setup>
import { provide, reactive } from 'vue'
import ToolWorkspace from '@/components/shared/ToolWorkspace.vue'
import { useInitialTab } from '@/composables/useInitialTab'
import { useWordApi } from './parts/useWordApi'
import SplitPanel from './parts/SplitPanel.vue'
import CutPanel from './parts/CutPanel.vue'
import MergePanel from './parts/MergePanel.vue'
import ReplacePanel from './parts/ReplacePanel.vue'

const TABS = [
  { name: 'split', label: '拆分 Word（多文件）' },
  { name: 'cut', label: '切割 Word（留范围）' },
  { name: 'merge', label: '合并 Word' },
  { name: 'replace', label: '批量替换' }
]

const props = defineProps({ initialTab: { type: String, default: '' } })
const activeTab = useInitialTab(TABS, () => props.initialTab, 'split')

const shared = reactive({
  loading: false,
  logs: []
})

const wordApi = useWordApi(shared)
const { openPath } = wordApi

provide('wordApi', wordApi)
provide('wordShared', shared)
</script>

<style scoped>
.log-panel {
  margin-top: 20px;
  padding-top: 20px;
  border-top: 1px solid var(--ppx-glass-border);
}
.log-panel header {
  margin-bottom: 12px;
}
.log-panel header h4 {
  margin: 0;
  color: var(--ppx-text-primary);
}
.log-panel header p {
  margin: 4px 0 0;
  color: var(--ppx-text-muted);
  font-size: 13px;
}
.log-entry {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.log-entry .log-sub {
  margin: 0;
  color: var(--ppx-text-muted);
  font-size: 12px;
}
</style>
