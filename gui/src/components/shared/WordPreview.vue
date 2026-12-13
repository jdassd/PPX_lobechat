<script setup>
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { callApi } from '../../utils/pyapi'
import SourceConversion from './SourceConversion.vue'
const props = defineProps({ file: { type: [Object, String], default: null }, hideConversion: Boolean })
const preview = ref(null)
const busy = ref(false)
const page = ref(1)
const renderPages = ref(false)
let requestId = 0
const resetPreview = () => {
  requestId += 1
  busy.value = false
  page.value = 1
  preview.value = null
}
watch([() => props.file, () => props.file?.path, renderPages], resetPreview, { flush: 'sync' })
const load = async (requestedPage = 1, continuing = false) => {
  if (!props.file) return
  const current = ++requestId
  busy.value = true
  try {
    const res = await callApi('word_preview', {
      filePath: props.file.path || props.file,
      offset: (requestedPage - 1) * 20,
      limit: 20,
      pageOffset: (requestedPage - 1) * 6,
      renderPages: renderPages.value,
      ...(continuing && preview.value?.sourceSignature ? { sourceSignature: preview.value.sourceSignature } : {})
    })
    if (current !== requestId) return
    if (!res.ok) throw new Error(res.message)
    page.value = requestedPage
    preview.value = res.data
  } catch (error) {
    if (current === requestId) {
      resetPreview()
      ElMessage.error(error.message)
    }
  } finally {
    if (current === requestId) busy.value = false
  }
}
</script>
<template>
  <section v-if="file" style="margin: 16px 0">
    <div class="preview-actions">
      <el-checkbox v-model="renderPages">显示排版预览（需要 LibreOffice）</el-checkbox>
      <el-button :loading="busy" @click="load()">{{ preview ? '重新预览文档' : '预览文档' }}</el-button>
      <SourceConversion v-if="!hideConversion" :files="[file]" />
    </div>
    <template v-if="preview">
      <p>{{ preview.blockCount }} 个内容块 · {{ preview.sectionCount }} 节。按页裁切遇到跨页内容块时会提示调整范围。</p>
      <div v-if="renderPages" style="display: grid; grid-template-columns: repeat(auto-fit, minmax(min(150px, 100%), 1fr)); gap: 12px">
        <figure v-for="(item, index) in preview.pages" :key="item.page" style="margin: 0">
          <el-image :src="item.preview" :alt="'第 ' + item.page + ' 页'" :initial-index="index" :preview-src-list="preview.pages.map((p) => p.preview)" style="width: 100%" />
          <figcaption>第 {{ item.page }} 页</figcaption>
        </figure>
      </div>
      <el-table v-else :data="preview.blocks">
        <el-table-column label="位置" width="90"
          ><template #default="{ row }">{{ row.index + 1 }}</template></el-table-column
        >
        <el-table-column label="类型" width="120"
          ><template #default="{ row }">{{ row.kind === 'tableRow' ? '表格行' : row.kind === 'group' ? '复合内容' : row.style || '段落' }}</template></el-table-column
        >
        <el-table-column prop="text" label="内容" show-overflow-tooltip />
        <el-table-column label="分节" width="70"
          ><template #default="{ row }">{{ row.sectionBreak ? '是' : '' }}</template></el-table-column
        >
      </el-table>
      <el-pagination :current-page="page" :page-size="renderPages ? 6 : 20" :total="renderPages ? preview.pageCount : preview.blockCount" :disabled="busy" layout="prev, pager, next, total" @update:current-page="load($event, true)" />
    </template>
  </section>
</template>

<style scoped>
.preview-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
}
</style>
