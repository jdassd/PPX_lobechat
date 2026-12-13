<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { ElMessageBox } from 'element-plus'
import { overlayStyle, useRedactionReview } from './useRedactionReview'

const props = defineProps({
  filePath: { type: String, required: true },
  password: { type: String, default: '' },
  query: { type: String, default: '' },
  selection: { type: Object, default: null },
  plan: { type: Object, default: null },
  startPage: { type: Number, default: 1 }
})
const emit = defineEmits(['apply', 'close'])
const { draft, dirty, page, total, loading, data, error, scroller, stroke, highlight, history, future, showMasks, zoom, current, marked, load, restore, add, remove, clearPage, start, draw, finish, cancel, apply } = useRedactionReview(props, emit)
const name = computed(() => props.filePath.split(/[\\/]/).pop())
const manual = ref(false)
const fields = ['左边', '上边', '右边', '下边']
const coords = reactive([10, 10, 90, 20])
const valid = computed(() => coords.every((value) => Number.isFinite(value) && value >= 0 && value <= 100) && coords[2] > coords[0] && coords[3] > coords[1])
const proposed = computed(() => (manual.value && valid.value && !showMasks.value ? coords.map((value) => value / 100) : null))
const percent = (value) => (value * 100).toFixed(1) + '%'
watch([page, showMasks], () => {
  manual.value = false
})
const insert = () => {
  if (!proposed.value || !data.value) return
  add(proposed.value)
  manual.value = false
}
const close = async () => {
  if (stroke.value) {
    cancel()
    return
  }
  if (dirty.value) {
    try {
      await ElMessageBox.confirm('放弃这次打开预览后对手动区域的修改？', '返回安全副本', { type: 'warning', confirmButtonText: '放弃修改', cancelButtonText: '继续核对' })
    } catch {
      return
    }
  }
  emit('close')
}
const shortcuts = (event) => {
  if (event.target?.closest('input, textarea, [contenteditable]') || !(event.metaKey || event.ctrlKey)) return
  if (event.key.toLowerCase() === 'z') {
    event.preventDefault()
    restore(!event.shiftKey)
  }
}
</script>

<template>
  <el-dialog :model-value="true" append-to-body destroy-on-close width="min(1100px, 96vw)" top="3vh" title="核对遮盖区域" :close-on-click-modal="false" :before-close="close">
    <section class="review" @keydown="shortcuts">
      <header class="tools">
        <strong :title="filePath">{{ name }}</strong>
        <el-button-group size="small">
          <el-button :disabled="loading || page <= 1" @click="load(page - 1)">上一页</el-button>
          <el-button :disabled="loading || page >= total" @click="load(page + 1)">下一页</el-button>
        </el-button-group>
        <el-input-number v-if="total" size="small" aria-label="当前页" :model-value="page" :min="1" :max="total" :step="1" :precision="0" :disabled="loading" controls-position="right" @change="load" />
        <span v-if="total">/ {{ total }} 页</span>
        <el-select v-if="marked.length" aria-label="定位已标记页" placeholder="已标记页" size="small" :disabled="loading" :model-value="marked.includes(page) ? page : undefined" filterable @change="load">
          <el-option v-for="number in marked" :key="number" :value="number" :label="'第 ' + number + ' 页'" />
        </el-select>
        <el-select v-model="zoom" aria-label="页面缩放" size="small" class="zoom">
          <el-option v-for="amount in [75, 100, 125, 150, 200]" :key="amount" :value="amount" :label="amount === 100 ? '适应宽度' : amount + '%'" />
        </el-select>
      </header>
      <div class="layout">
        <div ref="scroller" class="page-scroll" tabindex="0" aria-label="原页图像和待遮盖区域">
          <div v-if="error" class="state" role="alert">
            <p>{{ error }}</p>
            <el-button size="small" @click="load(page)">重新读取</el-button>
          </div>
          <div v-else-if="!data" class="state" role="status">正在读取第 {{ page }} 页…</div>
          <div v-else class="page" :class="{ masked: showMasks }" :style="{ width: zoom + '%' }" @pointerdown="start" @pointermove="draw" @pointerup="finish" @pointercancel="cancel" @lostpointercapture="cancel" @dragstart.prevent>
            <img :src="data.preview" :alt="'第 ' + page + ' 页'" draggable="false" />
            <span v-for="(box, index) in data.matches" :key="'hit-' + index" class="mark match" :style="overlayStyle(box)"></span>
            <span v-for="(item, index) in current" :key="item.index" class="mark" :class="{ highlighted: highlight === item.index }" :style="overlayStyle(item.relativeRect)">
              <b v-if="!showMasks">{{ index + 1 }}</b>
            </span>
            <span v-if="stroke || proposed" class="mark drawing" :style="overlayStyle(stroke?.rect || proposed)"></span>
          </div>
        </div>
        <aside class="side">
          <div class="line">
            <strong>第 {{ page }} 页</strong>
            <el-switch v-model="showMasks" size="small" active-text="模拟遮盖" :disabled="!data" />
          </div>
          <p v-if="showMasks">仅模拟黑块位置。关闭模拟后可继续框选。</p>
          <p v-else>在左侧拖动框选签名、图片或文字。放大可细调位置。</p>
          <div class="key" role="status">
            <span v-if="query" class="hit">文字命中 {{ data?.matches?.length ?? '…' }}</span>
            <span>手动框选 {{ current.length }}</span>
          </div>
          <div class="line controls">
            <el-button-group size="small">
              <el-button :disabled="loading || !history.length" @click="restore()">撤销</el-button>
              <el-button :disabled="loading || !future.length" @click="restore(false)">重做</el-button>
            </el-button-group>
            <el-button size="small" text :disabled="loading || !current.length" @click="clearPage">清空本页手动框</el-button>
          </div>
          <el-button v-if="!showMasks" size="small" plain :disabled="!data" @click="manual = !manual">{{ manual ? '收起位置输入' : '按位置添加区域' }}</el-button>
          <div v-if="manual && !showMasks" class="coordinate-panel">
            <p>用页面宽高的百分比填写，从左上角起算。</p>
            <div class="coordinates">
              <label v-for="(label, index) in fields" :key="label"
                >{{ label }} %
                <el-input-number v-model="coords[index]" :precision="1" :min="0" :max="100" :controls="false" size="small" :aria-label="label + '百分比'" />
              </label>
            </div>
            <p v-if="!valid" role="alert">右边和下边应分别大于左边和上边。</p>
            <el-button size="small" type="primary" :disabled="!valid || !data" @click="insert">添加虚线框</el-button>
          </div>
          <ul v-if="current.length" aria-label="当前页手动区域">
            <li v-for="(item, index) in current" :key="item.index" :class="{ selected: highlight === item.index }" @mouseenter="highlight = item.index" @focusin="highlight = item.index">
              <span
                >区域 {{ index + 1 }}<small>左 {{ percent(item.relativeRect[0]) }} · 上 {{ percent(item.relativeRect[1]) }}</small></span
              >
              <el-button size="small" text :aria-label="'移除区域 ' + (index + 1)" @click="remove(item.index)">移除</el-button>
            </li>
          </ul>
          <p v-if="query">文字命中会在整份文档上应用。这里只显示当前页，手动框选可单独移除。</p>
          <p v-if="plan?.rowCount > plan?.rows?.length">页码下拉列出前 {{ plan.rows.length }} 项和已查看页面中的文字命中页，以及所有手动标记页。</p>
        </aside>
      </div>
      <footer class="tools">
        <span aria-live="polite">共 {{ draft.length }} 个手动区域。确认后返回设置，生成副本时才会生效。</span>
        <el-button @click="close">返回</el-button>
        <el-button type="primary" :disabled="!data || loading || !!stroke || manual" @click="apply">{{ dirty ? '确认区域' : '完成核对' }}</el-button>
      </footer>
    </section>
  </el-dialog>
</template>

<style scoped>
.review {
  display: flex;
  flex-direction: column;
  gap: 12px;
  font-size: 13px;
  color: var(--ppx-text-primary);
}
.tools,
.line,
.key,
li {
  display: flex;
  align-items: center;
  gap: 6px 10px;
  flex-wrap: wrap;
}
.tools > strong,
footer > span {
  min-width: 140px;
  flex: 1;
}
.tools > strong {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tools .el-input-number,
.coordinates .el-input-number {
  width: 84px;
}
.tools .el-select {
  width: 118px;
}
.tools .zoom {
  width: 100px;
}
.tools .el-button + .el-button {
  margin-left: 0;
}
.layout {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 246px;
  height: min(64vh, 900px);
  min-height: 0;
  gap: 16px;
}
.page-scroll,
.side {
  overflow: auto;
  overscroll-behavior: contain;
  min-height: 0;
}
.page-scroll {
  background: var(--ppx-bg-base);
  padding: 12px;
  border: 1px solid var(--ppx-glass-border);
  border-radius: var(--ppx-radius-sm);
}
.state {
  text-align: center;
  margin: 14% auto;
  max-width: 32em;
  line-height: 1.6;
}
.page {
  position: relative;
  margin: auto;
  cursor: crosshair;
  user-select: none;
  touch-action: none;
  box-shadow: 0 1px 6px rgb(0 0 0 / 16%);
}
.page img {
  width: 100%;
  height: auto;
  display: block;
  pointer-events: none;
}
.mark {
  pointer-events: none;
  position: absolute;
  box-sizing: border-box;
  background: rgb(20 97 201 / 28%);
  border: 1px solid #145cb6;
}
.mark b {
  position: absolute;
  bottom: 100%;
  left: -1px;
  font-size: 10px;
  line-height: 14px;
  min-width: 14px;
  text-align: center;
  color: white;
  background: #145cb6;
}
.mark.highlighted {
  outline: 2px solid #145cb6;
}
.mark.match {
  background: rgb(220 107 0 / 29%);
  border-color: #bc5500;
}
.mark.drawing {
  border: 2px dashed #145cb6;
  background: transparent;
}
.masked {
  cursor: default;
  touch-action: pan-x pan-y;
}
.masked .mark {
  background: black;
  border: 0;
  outline: none;
}
.line,
li {
  justify-content: space-between;
}
.side {
  display: flex;
  flex-direction: column;
  padding-right: 6px;
  gap: 12px;
}
.side > * {
  flex-shrink: 0;
}
.side p,
small,
footer span {
  margin: 0;
  line-height: 1.5;
  font-size: 12px;
  color: var(--ppx-text-muted);
}
.key span {
  border-left: 4px solid #145cb6;
  padding-left: 6px;
}
.key .hit {
  border-color: #bc5500;
}
.side .el-button + .el-button {
  margin-left: 0;
}
.coordinate-panel,
.coordinates {
  display: grid;
  gap: 8px;
}
.coordinates {
  grid-template-columns: 1fr 1fr;
  font-size: 12px;
}
ul {
  padding: 0;
  margin: 0;
  list-style: none;
}
li {
  padding: 6px;
  border-top: 1px solid var(--ppx-glass-border);
}
li.selected {
  background: var(--ppx-bg-active);
}
small {
  display: block;
}
@media (max-width: 760px), (max-height: 600px) {
  .layout {
    grid-template-columns: minmax(0, 1fr) 210px;
    gap: 8px;
    height: 56vh;
  }
  .page-scroll {
    padding: 5px;
  }
}
@media (max-width: 580px) {
  .layout {
    grid-template-columns: 1fr;
    grid-template-rows: 44vh auto;
    height: auto;
  }
  .side {
    max-height: 23vh;
  }
}
</style>
