<script setup>
import { computed, ref } from 'vue'

import { useTextOperation } from '@/utils/textTransforms'
import { useDraft } from '@/utils/workspace'
import TextResult from './TextResult.vue'

// The token and decoded claims live only in this mounted component.
const token = ref('')
const preferences = useDraft('text/parts/JwtPanel/state', { utc: false })
const { execute, loading, result, error } = useTextOperation('text_decode_jwt', () => ({ token: token.value }))
const labels = { iat: '签发', nbf: '生效', exp: '过期' }
const status = computed(() => {
  const info = result.value
  if (!info) return ''
  if (info.invalidTimes) return '时间声明有误'
  if (info.expired) return '已超过声明的有效期'
  if (info.notYetValid) return '尚未生效'
  if (info.issuedInFuture) return '签发时间在未来'
  if (!info.claimTimes?.exp?.valid) return '未声明过期时间'
  return '尚未到声明的过期时间'
})
const remaining = computed(() => {
  const seconds = result.value?.remainingSeconds
  if (!Number.isFinite(seconds) || result.value.invalidTimes) return ''
  const span = Math.ceil(Math.abs(seconds))
  const parts = []
  if (span >= 86400) parts.push(Math.floor(span / 86400) + ' 天')
  if (span >= 3600) parts.push(Math.floor((span % 86400) / 3600) + ' 小时')
  if (span >= 60) parts.push(Math.floor((span % 3600) / 60) + ' 分钟')
  if (span < 3600) parts.push((span % 60) + ' 秒')
  return (seconds <= 0 ? '已过期 ' : '距过期 ') + parts.join(' ')
})
const formattedTime = (iso) => {
  if (!iso) return '无法解析'
  const date = new Date(iso)
  if (!Number.isFinite(date.getTime())) return '无法解析'
  return preferences.utc ? date.toISOString().replace('T', ' ').replace('Z', ' UTC') : date.toLocaleString('zh-CN', { hour12: false })
}
</script>

<template>
  <section class="panel">
    <header>
      <h4>JWT 本地诊断</h4>
      <p>只在本机解码 Header、Payload 和时间声明。令牌与结果不会保存到参数预设或任务历史。</p>
    </header>
    <el-alert title="签名未验证，显示的声明不能作为身份或授权依据。" type="warning" :closable="false" show-icon />
    <el-input v-model="token" class="token" type="textarea" :rows="5" resize="vertical" autocomplete="off" spellcheck="false" aria-label="JWT" placeholder="粘贴三段 JWT，也可带 Bearer 前缀" @keydown.ctrl.enter.prevent="token.trim() && execute()" @keydown.meta.enter.prevent="token.trim() && execute()" />
    <div class="actions">
      <el-button type="primary" :loading="loading" :disabled="!token.trim()" @click="execute">解码并诊断</el-button>
      <el-button :disabled="!token" @click="token = ''">清空内容</el-button>
      <span v-if="error" class="error" role="alert">{{ error.message }}</span>
    </div>
    <template v-if="result">
      <div class="summary">
        <el-tag type="info" effect="plain">算法 {{ result.algorithm || '未声明' }}</el-tag>
        <el-tag type="warning" effect="plain">{{ result.signaturePresent ? '携带签名 · ' + result.signatureBytes + ' B · 未验证' : '无签名' }}</el-tag>
        <el-tag :type="result.invalidTimes || result.expired || result.notYetValid ? 'danger' : 'info'" effect="plain">{{ status }}</el-tag>
        <strong v-if="remaining">{{ remaining }}</strong>
      </div>
      <ul v-if="result.warnings.length > 1" class="warnings">
        <li v-for="warning in result.warnings.slice(1)" :key="warning">{{ warning }}</li>
      </ul>
      <div class="actions">
        <span>本次检查时间 {{ formattedTime(result.checkedAt) }}</span>
        <el-switch v-model="preferences.utc" inactive-text="本地时间" active-text="UTC" />
      </div>
      <div class="times">
        <section v-for="(label, key) in labels" :key="key">
          <strong>{{ label }} · {{ key }}</strong>
          <span>{{ result.claimTimes[key] ? formattedTime(result.claimTimes[key].iso) : '未声明' }}</span>
        </section>
      </div>
      <div class="decoded">
        <TextResult title="Header" :content="result.headerText" no-copy />
        <TextResult title="Payload" :content="result.payloadText" no-copy />
      </div>
    </template>
  </section>
</template>

<style scoped>
.token {
  margin-top: 14px;
}
.token :deep(.el-textarea__inner) {
  font-family: var(--ppx-font-mono);
}
.actions,
.summary {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  margin: 12px 0;
  font-size: 13px;
  color: var(--ppx-text-secondary);
}
.actions .el-button + .el-button {
  margin-left: 0;
}
.error {
  color: var(--el-color-danger);
}
.warnings {
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.8;
  color: var(--ppx-text-secondary);
}
.times,
.decoded {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(185px, 100%), 1fr));
  gap: 10px;
  margin-top: 14px;
}
.times section {
  display: grid;
  gap: 6px;
  padding: 12px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-md);
  color: var(--ppx-text-secondary);
  font-size: 13px;
  overflow-wrap: anywhere;
}
.times strong {
  color: var(--ppx-text-primary);
}
.decoded {
  grid-template-columns: repeat(auto-fit, minmax(min(270px, 100%), 1fr));
}
</style>
