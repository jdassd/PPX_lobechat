<script setup>
defineProps({
  plan: { type: Object, default: null },
  error: { type: String, default: '' }
})
</script>

<template>
  <el-alert v-if="error" :title="error" type="error" :closable="false" show-icon />
  <section v-else-if="plan" class="pdf-plan" aria-live="polite">
    <header>
      <strong>{{ plan.msg }}</strong>
      <span>仅检查，未生成文件。同名输出会自动加序号。</span>
    </header>
    <el-scrollbar max-height="200px">
      <div v-for="(row, index) in plan.rows" :key="index" class="plan-entry">
        <span>{{ index + 1 }}</span>
        <b :title="row.name">{{ row.name }}</b>
        <span>{{ row.detail }}</span>
        <span v-if="row.count">{{ row.count }} 页</span>
        <slot name="action" :row="row" />
      </div>
    </el-scrollbar>
    <p v-if="plan.rows.length < plan.rowCount">仅列出前 {{ plan.rows.length }} 项，统计包含全部 {{ plan.rowCount }} 项。</p>
  </section>
</template>

<style scoped>
.pdf-plan {
  padding: 12px 14px;
  border-radius: var(--ppx-radius-md);
  border: 1px solid var(--ppx-glass-border);
  background: var(--ppx-bg-base);
  font-size: 13px;
}
.pdf-plan header,
.plan-entry {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 6px 12px;
  flex-wrap: wrap;
}
.pdf-plan header {
  margin: 0 0 8px;
}
.plan-entry {
  border-top: 1px solid var(--ppx-glass-border);
  padding: 7px 0;
  font-variant-numeric: tabular-nums;
}
.plan-entry b {
  flex: 1 1 110px;
  font-weight: 500;
}
.plan-entry > * {
  min-width: 0;
  overflow-wrap: anywhere;
}
.plan-entry span,
.pdf-plan header span,
.pdf-plan p {
  color: var(--ppx-text-muted);
  font-size: 12px;
}
.pdf-plan p {
  margin: 6px 0 0;
}
</style>
