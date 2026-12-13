<script setup>
import { computed } from 'vue'
import { useDraft } from '@/utils/workspace'
import PdfPagePicker from '../../shared/PdfPagePicker.vue'
import { usePdfOperation } from './usePdfOperation'
import PdfSource from './PdfSource.vue'
import PdfDestination from './PdfDestination.vue'
import PdfPlan from './PdfPlan.vue'
import PdfResults from './PdfResults.vue'

const emit = defineEmits(['switch-tab'])
const form = useDraft('pdf/parts/CutPanel/form', {
  file: null,
  outputDir: '',
  outputName: '摘录.pdf',
  mode: 'range',
  startPage: 1,
  endPage: 1,
  pageSpec: '',
  multi: false,
  separatePages: false,
  password: ''
})

const outputMode = computed({
  get: () => (form.separatePages ? 'separate' : form.mode === 'custom' && form.multi ? 'groups' : 'single'),
  set: (value) => {
    form.multi = value === 'groups'
    form.separatePages = value === 'separate'
  }
})
const { shared, checking, error, plan, result, inspect, applyPages, run } = usePdfOperation(() => ({
  method: outputMode.value === 'single' ? 'pdf_cut' : 'pdf_multi_cut',
  inputAssets: [form.file],
  options: {
    filePath: form.file?.path,
    password: form.password,
    outputDir: form.outputDir,
    outputName: form.outputName,
    mode: form.mode,
    multi: outputMode.value === 'groups',
    separatePages: form.separatePages,
    startPage: form.mode === 'range' ? form.startPage : undefined,
    endPage: form.mode === 'range' ? form.endPage : undefined,
    pageSpec: form.mode === 'custom' ? form.pageSpec : ''
  }
}))
</script>

<template>
  <section class="panel">
    <header class="panel-header-flex">
      <div>
        <h4>按页码摘取页面</h4>
        <p>只导出需要的页面，原文件保持不变。</p>
      </div>
      <el-button link type="primary" @click="emit('switch-tab', 'split', form.file)">{{ form.file ? '用此文件拆分整本' : '拆分整本' }} →</el-button>
    </header>
    <el-form :model="form" label-width="110px" class="cut-form">
      <PdfSource :form="form" route="pdf/cut" />
      <el-form-item label="选择页面">
        <el-radio-group v-model="form.mode">
          <el-radio-button label="range">区间</el-radio-button>
          <el-radio-button label="custom">指定页码</el-radio-button>
          <el-radio-button label="odd">奇数页</el-radio-button>
          <el-radio-button label="even">偶数页</el-radio-button>
          <el-radio-button label="landscape">横向页</el-radio-button>
          <el-radio-button label="portrait">纵向页</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <el-form-item v-if="form.mode === 'range'" label="起止页">
        <div class="field-row pdf-range">
          <el-input-number v-model="form.startPage" :min="1" :precision="0" aria-label="开始页" />
          <span>至</span>
          <el-input-number v-model="form.endPage" :min="1" :precision="0" aria-label="结束页" />
        </div>
      </el-form-item>
      <el-form-item v-else-if="form.mode === 'custom'" label="页码列表">
        <el-input v-model="form.pageSpec" placeholder="示例：1-3,5,8；支持用分号或换行分隔多个区间" type="textarea" :rows="2" />
        <PdfPagePicker v-if="form.file?.path && outputMode !== 'groups'" :file-path="form.file.path" :password="form.password" :page-spec="form.pageSpec" :disabled="checking || shared.loading" @apply="applyPages(form, $event)" />
        <span class="pdf-note">{{ outputMode === 'groups' ? '每行或每个分号为一组。例如 1-3,5；8-10 会生成两份文件。' : '按输入顺序提取，重复页只取一次。' }}</span>
      </el-form-item>
      <el-form-item label="导出方式">
        <el-radio-group v-model="outputMode">
          <el-radio-button label="single">合为一份</el-radio-button>
          <el-radio-button label="separate">每页一份</el-radio-button>
          <el-radio-button v-if="form.mode === 'custom'" label="groups">每组一份</el-radio-button>
        </el-radio-group>
      </el-form-item>
      <PdfDestination :form="form" :name-label="outputMode === 'single' ? '输出文件名' : '文件名前缀'" name-hint="例如：摘录.pdf" :directory-hint="outputMode === 'single' ? '留空使用源文件所在目录' : '留空在原位置新建摘录目录'" />
      <el-form-item>
        <el-button :loading="checking" :disabled="!form.file || shared.loading" @click="inspect">检查选页</el-button>
        <el-button type="primary" :loading="shared.loading" :disabled="!form.file || checking" @click="run">生成新 PDF</el-button>
      </el-form-item>
    </el-form>
    <PdfPlan :plan="plan" :error="error" />
    <PdfResults :result="result" />
  </section>
</template>
