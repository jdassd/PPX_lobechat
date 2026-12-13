<script setup>
import { computed } from 'vue'
import { useDraft } from '@/utils/workspace'
import { usePdfOperation } from './usePdfOperation'
import PdfSource from './PdfSource.vue'
import PdfDestination from './PdfDestination.vue'
import PdfPlan from './PdfPlan.vue'
import PdfResults from './PdfResults.vue'

const emit = defineEmits(['switch-tab'])
const form = useDraft('pdf/parts/SplitPanel/form', {
  file: null,
  outputDir: '',
  outputName: '',
  splitMode: 'pages',
  splitPoints: '',
  maxMegabytes: 10,
  pagesPerFile: 1,
  password: ''
})
const title = computed(() => ({ pages: '按固定页数拆分', size: '按文件大小拆分', bookmarks: '按一级书签拆分', points: '按分割点拆分' })[form.splitMode])
const { shared, checking, error, plan, result, inspect, run } = usePdfOperation(() => ({
  method: 'pdf_split',
  inputAssets: [form.file],
  options: {
    filePath: form.file?.path,
    password: form.password,
    splitMode: form.splitMode,
    maxMegabytes: form.splitMode === 'size' ? form.maxMegabytes : undefined,
    pagesPerFile: form.splitMode === 'pages' ? form.pagesPerFile : undefined,
    splitPoints: form.splitMode === 'points' ? form.splitPoints : '',
    outputDir: form.outputDir,
    outputName: form.outputName
  }
}))
</script>

<template>
  <section class="panel">
    <header class="panel-header-flex">
      <div>
        <h4>{{ title }}</h4>
        <p>按原顺序拆分整份文档，所有页面都会保留。同名文件自动避让。</p>
      </div>
      <el-button link type="primary" @click="emit('switch-tab', 'cut', form.file)">{{ form.file ? '用此文件提取页面' : '按页码摘取' }} →</el-button>
    </header>
    <el-form :model="form" label-width="110px">
      <PdfSource :form="form" route="pdf/split" />
      <el-form-item label="拆分方式">
        <el-radio-group v-model="form.splitMode">
          <el-radio-button label="pages">固定页数</el-radio-button>
          <el-radio-button label="size">文件大小</el-radio-button>
          <el-radio-button label="bookmarks">一级书签</el-radio-button>
          <el-radio-button label="points">分割点</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.splitMode === 'pages'" label="每个文件页数">
        <el-input-number v-model="form.pagesPerFile" :min="1" :precision="0" />
      </el-form-item>
      <el-form-item v-else-if="form.splitMode === 'size'" label="每份上限">
        <el-input-number v-model="form.maxMegabytes" :precision="1" :min="0.1" :step="1" />
        <span> MB</span>
        <span class="pdf-note">1 MB 按 1,000,000 字节计算。需逐份核算体积，单页超过上限时会停止。</span>
      </el-form-item>
      <el-form-item v-else-if="form.splitMode === 'points'" label="在这些页之后">
        <el-input v-model="form.splitPoints" placeholder="例如 3,9 将拆为 1–3 页、4–9 页、10 页至末页" />
      </el-form-item>
      <el-form-item v-else label="书签规则">
        <span class="pdf-note">每个一级书签所在页另起一份，同页书签合并。首个书签前的页面单独保存。</span>
      </el-form-item>
      <PdfDestination :form="form" name-label="文件名前缀" name-hint="例如：合同 → 合同_part001.pdf" directory-hint="留空在原位置新建拆分目录" />
      <el-form-item>
        <el-button :loading="checking" :disabled="!form.file || shared.loading" @click="inspect">预览拆分</el-button>
        <el-button type="primary" :loading="shared.loading" :disabled="!form.file || checking" @click="run">开始拆分</el-button>
      </el-form-item>
    </el-form>
    <PdfPlan :plan="plan" :error="error" />
    <PdfResults :result="result" />
  </section>
</template>
