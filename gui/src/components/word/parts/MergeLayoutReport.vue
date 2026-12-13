<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({ items: { type: Array, required: true } })
const template = computed(() => props.items[0])
const compared = computed(() => props.items.slice(1).filter((item) => !item.error).length)
const differences = computed(() => props.items.filter((item) => item.changes?.length).length)
const needsReview = (item) => !!(item.error || item.notes?.length || item.changes?.length)
const review = computed(() => props.items.filter(needsReview))
const onlyReview = ref(false)
const expanded = ref(null)
const page = ref(1)
const size = 5
const rows = computed(() => (onlyReview.value ? review.value : props.items))
const visible = computed(() => rows.value.slice((page.value - 1) * size, page.value * size))
const fields = [
  ['paper', '纸张与方向', ['纸张', '方向']],
  ['margins', '页边距', ['页边距']],
  ['header', '页眉', ['页眉']],
  ['footer', '页脚', ['页脚']],
  ['numbering', '页码设置', ['页码设置']]
]
const sectionLabel = (group) => (group.first === group.last ? '第 ' + group.first + ' 节' : '第 ' + group.first + ' 至 ' + group.last + ' 节')
const visibleGroups = (item) => (expanded.value === item.index ? item.groups : item.groups.slice(-1))
watch(onlyReview, () => {
  page.value = 1
  expanded.value = null
})
watch(page, () => {
  expanded.value = null
})
</script>

<template>
  <section class="layout-report" aria-label="文档版式对照">
    <div class="report-summary" role="status">
      <strong v-if="template?.error">首份文档读取失败，其他文档仅列出版式，不更换模板。</strong>
      <strong v-else-if="compared">与首份文档末节设置相比，{{ compared }} 份中有 {{ differences }} 份存在差异</strong>
      <strong v-else>主模板的版式设置</strong>
      <el-checkbox v-if="review.length && review.length < items.length" v-model="onlyReview">只看差异和提示（{{ review.length }}）</el-checkbox>
    </div>
    <p v-if="template && !template.error" class="description">主模板为《{{ template.fileName }}》。后续文档末节的纸张与页边距通常沿用主模板，其余分节可能影响相邻内容。页眉页脚仅比较定义和位置，实际样式请查看排版预览。</p>
    <article v-for="item in visible" :key="item.index" class="document-row">
      <div class="document-title">
        <strong :title="item.path">{{ item.index }}. {{ item.fileName || item.path }}</strong>
        <el-tag v-if="item.index === 1" size="small">主模板</el-tag>
        <el-tag v-if="item.error" size="small" type="danger">读取失败</el-tag>
        <el-tag v-else-if="item.changes.length" type="warning" size="small">{{ item.changes.join('、') }}有差异</el-tag>
        <span v-else-if="item.index !== 1 && !template?.error" class="matched">所查设置未见差异</span>
        <el-button v-if="item.groups?.length > 1" size="small" type="primary" text :aria-expanded="expanded === item.index" @click="expanded = expanded === item.index ? null : item.index"> {{ expanded === item.index ? '仅看末节' : '查看分节设置' }}（共 {{ item.sectionCount }} 节） </el-button>
      </div>
      <p v-if="item.error" class="error">{{ item.error }}</p>
      <template v-else>
        <div v-for="group in visibleGroups(item)" :key="group.first" class="section-row">
          <p v-if="item.sectionCount > 1">{{ sectionLabel(group) }}{{ group.last === item.sectionCount ? (group.first === group.last ? '（末节）' : '（含末节）') : '' }} · {{ group.layout.breakType || '文档起始' }}</p>
          <dl>
            <div v-for="[key, label, variants] in fields" :key="key" :class="{ changed: variants.some((field) => group.layout.changes.includes(field)) }">
              <dt>{{ label }}</dt>
              <dd>{{ group.layout[key] }}</dd>
            </div>
          </dl>
        </div>
        <p v-if="item.notes.length" class="notice">{{ item.notes.join('。') }}。</p>
      </template>
    </article>
    <el-pagination v-if="rows.length > size" v-model:current-page="page" :page-size="size" :total="rows.length" :pager-count="5" layout="prev, pager, next, total" small />
  </section>
</template>

<style scoped>
.layout-report {
  margin-top: 14px;
  padding: 0 16px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}
.report-summary,
.document-title {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 10px;
}
.report-summary {
  justify-content: space-between;
  padding-top: 12px;
}
.layout-report p,
dl,
dd {
  margin: 0;
}
.description,
.matched,
.section-row p,
dt {
  color: var(--ppx-text-muted);
}
.layout-report .description {
  margin: 4px 0 12px;
}
.document-row {
  padding: 12px 0;
  border-top: 1px solid var(--ppx-glass-border);
}
.document-title .el-tag {
  white-space: normal;
  height: auto;
  min-height: 20px;
  line-height: 1.5;
}
.section-row,
.document-row .notice {
  margin-top: 6px;
}
dl {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(230px, 100%), 1fr));
  gap: 5px 16px;
}
dt {
  font-size: 12px;
}
.changed dt,
.notice {
  color: var(--el-color-warning-dark-2);
}
.changed dt {
  font-weight: 600;
}
.error {
  color: var(--el-color-danger);
}
.el-pagination {
  padding: 10px 0;
  border-top: 1px solid var(--ppx-glass-border);
}
</style>
