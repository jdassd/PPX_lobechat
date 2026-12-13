import { computed, nextTick, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { trackUnsavedChanges } from '@/composables/useExitNotice'
import { readPdf } from './usePdfOperation'

const clamp = (value) => Math.min(1, Math.max(0, value))
function point(event) {
  const box = event.currentTarget.getBoundingClientRect()
  if (!box.width || !box.height) return null
  return [clamp((event.clientX - box.left) / box.width), clamp((event.clientY - box.top) / box.height)]
}

function rectangle([x, y], [u, v]) {
  return [Math.min(x, u), Math.min(y, v), Math.max(x, u), Math.max(y, v)]
}

export function overlayStyle([left, top, right, bottom]) {
  return { left: left * 100 + '%', top: top * 100 + '%', width: (right - left) * 100 + '%', height: (bottom - top) * 100 + '%' }
}

export function useRedactionReview(props, emit) {
  // A draft contains only source-page fractions. Never retain the rendered
  // page or a requested word in a preset, a task argument or undo history.
  const initial = props.selection?.redactions || []
  const draft = shallowRef(initial)
  const page = ref(props.startPage)
  const total = ref(0)
  const data = shallowRef(null)
  const loading = ref(false)
  const error = ref('')
  const scroller = ref(null)
  const stroke = shallowRef(null)
  const highlight = ref(-1)
  const history = shallowRef([])
  const future = shallowRef([])
  const showMasks = ref(false)
  const zoom = ref(100)
  let revision = 0
  let signature = props.selection?.sourceSignature || props.plan?.sourceSignature || ''
  const dirty = computed(() => draft.value !== initial)
  trackUnsavedChanges(dirty)

  const current = computed(() => draft.value.map((item, index) => ({ ...item, index })).filter((item) => item.page === page.value))
  const textPages = ref(new Set((props.plan?.rows || []).filter((row) => row.textCount > 0).map((row) => row.page)))
  const marked = computed(() => {
    const pages = new Set(textPages.value)
    draft.value.forEach((item) => pages.add(item.page))
    return [...pages].sort((a, b) => a - b)
  })

  async function load(number) {
    if (loading.value || !Number.isInteger(number) || number < 1 || (total.value && number > total.value)) return
    const mine = ++revision
    loading.value = true
    data.value = null
    error.value = ''
    stroke.value = null
    highlight.value = -1
    page.value = number
    try {
      const response = await readPdf('pdf_plan_preview', {
        method: 'pdf_secure',
        filePath: props.filePath,
        sourcePassword: props.password,
        redactText: props.query,
        redactLines: true,
        previewPage: number,
        ...(signature ? { sourceSignature: signature } : {})
      })
      if (revision !== mine) return
      if (!response.preview || response.page !== number || !response.sourceSignature || (signature && response.sourceSignature !== signature)) throw new Error('源文件已变化，请清空已有手动区域，再重新核对。')
      signature = response.sourceSignature
      total.value = response.pageCount
      if (response.matches?.length) textPages.value.add(number)
      data.value = response
      await nextTick()
      if (scroller.value) scroller.value.scrollTop = scroller.value.scrollLeft = 0
    } catch (cause) {
      if (revision === mine) error.value = cause?.message || '页面读取失败'
    } finally {
      if (revision === mine) loading.value = false
    }
  }

  function change(next, index = -1) {
    history.value = [...history.value.slice(-49), { page: page.value, regions: draft.value }]
    future.value = []
    draft.value = next
    highlight.value = index
  }

  function restore(back = true) {
    if (loading.value || stroke.value) return
    const [from, to] = back ? [history, future] : [future, history]
    if (!from.value.length) return
    const previous = from.value[from.value.length - 1]
    to.value = [...to.value, { page: previous.page, regions: draft.value }]
    from.value = from.value.slice(0, -1)
    draft.value = previous.regions
    highlight.value = -1
    if (page.value !== previous.page) load(previous.page)
  }

  function add(rect) {
    if (!data.value) return
    const next = [...draft.value, { page: page.value, relativeRect: rect }]
    change(next, next.length - 1)
  }

  function remove(index) {
    change(draft.value.filter((_, position) => position !== index))
  }

  function clearPage() {
    if (current.value.length) change(draft.value.filter((item) => item.page !== page.value))
  }

  function start(event) {
    if (!data.value || stroke.value || event.button !== 0 || event.isPrimary === false || showMasks.value) return
    const origin = point(event)
    if (!origin) return
    event.currentTarget.setPointerCapture(event.pointerId)
    stroke.value = { id: event.pointerId, origin, rect: rectangle(origin, origin) }
  }

  function draw(event) {
    if (stroke.value?.id !== event.pointerId) return
    const end = point(event)
    if (end) stroke.value = { ...stroke.value, rect: rectangle(stroke.value.origin, end) }
  }

  function cancel(event) {
    if (!event || event.pointerId === stroke.value?.id) stroke.value = null
  }

  function finish(event) {
    if (stroke.value?.id !== event.pointerId) return
    draw(event)
    const { rect } = stroke.value
    const box = event.currentTarget.getBoundingClientRect()
    stroke.value = null
    if ((rect[2] - rect[0]) * box.width < 3 || (rect[3] - rect[1]) * box.height < 3) {
      ElMessage.info('请拖动框出要遮盖的区域')
      return
    }
    add(rect)
  }

  function apply() {
    if (!data.value || !signature || stroke.value || loading.value) return
    const selection = draft.value.length ? { sourceSignature: signature, redactions: draft.value } : null
    emit('apply', dirty.value ? selection : props.selection, signature)
    emit('close')
  }

  watch(
    [() => props.filePath, () => props.password, () => props.query],
    () => {
      revision++
      emit('close')
    },
    { flush: 'sync' }
  )
  onMounted(() => load(page.value))
  onBeforeUnmount(() => {
    revision++
  })
  return { draft, dirty, page, total, loading, data, error, scroller, stroke, highlight, history, future, showMasks, zoom, current, marked, load, restore, add, remove, clearPage, start, draw, finish, cancel, apply }
}
