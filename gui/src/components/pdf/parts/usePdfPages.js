import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { readPdf } from './usePdfOperation'

const pageSize = 24
const originalOrder = (count) => Array.from({ length: count }, (_, index) => ({ originalPage: index + 1, rotateBy: 0 }))
const pageNumbers = (pages) => pages.map((page) => page.originalPage)

export function usePdfPages(form) {
  const sourceSignature = ref('')
  const sourceCount = ref(0)
  const pages = shallowRef([])
  const thumbnails = shallowRef(new Map())
  const pageIndex = ref(1)
  const selected = shallowRef([])
  const selectedSet = computed(() => new Set(selected.value))
  const firstIndex = computed(() => (pageIndex.value - 1) * pageSize)
  const visiblePages = computed(() => pages.value.slice(firstIndex.value, firstIndex.value + pageSize))
  const loading = ref(false)
  const loadingThumbs = ref(false)
  const loadingOrientation = ref(false)
  const previewError = ref('')
  const range = ref('')
  const moveTarget = ref(1)
  const dragPage = ref(null)
  const undoStack = shallowRef([])
  const redoStack = shallowRef([])
  let anchor = null
  let session = 0
  let thumbRequest = 0
  let selectionRequest = 0
  let orientations = null

  function reset() {
    session++
    thumbRequest++
    selectionRequest++
    sourceSignature.value = ''
    sourceCount.value = 0
    pages.value = []
    thumbnails.value = new Map()
    pageIndex.value = 1
    selected.value = []
    loading.value = false
    loadingThumbs.value = false
    loadingOrientation.value = false
    previewError.value = ''
    range.value = ''
    moveTarget.value = 1
    dragPage.value = null
    undoStack.value = []
    redoStack.value = []
    anchor = null
    orientations = null
  }
  watch([() => form.filePath, () => form.password], reset, { flush: 'sync' })
  onBeforeUnmount(reset)

  // Only one native preview at a time. Reuse an in-flight read for the same
  // original pages. Waiting readers recheck their session and selection before
  // calling the bridge, so fast navigation skips screens that are already gone.
  let activePreview = null
  async function preview(options = {}, needed = () => true) {
    const owner = session
    const key = options.orientationsOnly ? 'orientation' : options.pageNumbers ? [...options.pageNumbers].sort((a, b) => a - b).join(',') : 'initial'
    while (activePreview && owner === session && needed()) {
      if (activePreview.owner === owner && activePreview.key === key) return activePreview.promise
      // The original caller reports its own error. The next screen can still load.
      await activePreview.promise.catch(() => null)
    }
    if (owner !== session || !needed()) return null
    const promise = readPdf('pdf_page_preview', {
      filePath: form.filePath,
      password: form.password,
      sourceSignature: sourceSignature.value,
      limit: pageSize,
      width: 180,
      ...options
    }).finally(() => {
      activePreview = null
    })
    activePreview = { owner, key, promise }
    return promise
  }
  const loadPages = async () => {
    if (!form.filePath || loading.value) return
    reset()
    const request = session
    loading.value = true
    try {
      const data = await preview()
      if (request !== session) return
      sourceCount.value = data.pageCount
      sourceSignature.value = data.sourceSignature
      thumbnails.value = new Map(data.pages.map((page) => [page.page, page.preview]))
      pages.value = originalOrder(data.pageCount)
    } catch (error) {
      if (request === session) previewError.value = error.message
    } finally {
      if (request === session) loading.value = false
    }
  }

  const loadVisible = async () => {
    const id = ++thumbRequest
    const visible = pageNumbers(visiblePages.value)
    const missing = visible.filter((number) => !thumbnails.value.has(number))
    loadingThumbs.value = false
    if (!missing.length || !sourceSignature.value) return
    previewError.value = ''
    loadingThumbs.value = true
    try {
      const data = await preview({ pageNumbers: missing }, () => id === thumbRequest)
      if (id !== thumbRequest || !data) return
      if (sourceSignature.value !== data.sourceSignature) throw new Error('源文件已变化，请重新载入后再编辑')
      const cache = new Map(thumbnails.value)
      data.pages.forEach((page) => cache.set(page.page, page.preview))
      // Cache up to four screens, never evict a thumbnail currently on screen.
      for (const key of cache.keys()) {
        if (cache.size <= pageSize * 4) break
        if (!visible.includes(key)) cache.delete(key)
      }
      thumbnails.value = cache
    } catch (error) {
      if (id === thumbRequest) previewError.value = error.message
    } finally {
      if (id === thumbRequest) loadingThumbs.value = false
    }
  }
  watch(() => pageNumbers(visiblePages.value).join(','), loadVisible)

  const select = (numbers, lastClicked = null) => {
    selectionRequest++
    loadingOrientation.value = false
    selected.value = numbers
    anchor = lastClicked
  }
  const toggle = (number, shift = false) => {
    const values = new Set(selected.value)
    const start = shift && anchor ? pages.value.findIndex((page) => page.originalPage === anchor) : -1
    if (start >= 0) {
      const end = pages.value.findIndex((page) => page.originalPage === number)
      for (let index = Math.min(start, end); index <= Math.max(start, end); index++) {
        values.add(pages.value[index].originalPage)
      }
    } else if (values.has(number)) values.delete(number)
    else values.add(number)
    select([...values], number)
  }
  const selectRange = () => {
    const values = new Set()
    const tokens = range.value
      .trim()
      .replace(/\s*[-–—]\s*/g, '-')
      .split(/[,，;；\s]+/)
      .filter(Boolean)
    if (!tokens.length) return ElMessage.warning('请输入原页码范围')
    for (const token of tokens) {
      const match = /^(\d+)(?:-(\d+))?$/.exec(token)
      if (!match) return ElMessage.warning('请按原页码输入，例如 1-8,12')
      const start = Number(match[1])
      const end = Number(match[2] || start)
      if (start < 1 || end > sourceCount.value || end < start) return ElMessage.warning('页码范围无效，请核对原文档页数')
      for (let number = start; number <= end; number++) values.add(number)
    }
    const current = pageNumbers(pages.value).filter((number) => values.has(number))
    select(current)
    if (current.length !== values.size) ElMessage.warning('已移除的页面不会被选中，需要时请先撤销删除')
  }

  const selectPreset = async (mode) => {
    const numbers = pageNumbers(pages.value)
    if (mode === 'all') return select(numbers)
    if (mode === 'none') return select([])
    if (mode === 'visible') return select(pageNumbers(visiblePages.value))
    if (mode === 'invert') return select(numbers.filter((number) => !selectedSet.value.has(number)))
    if (mode === 'odd' || mode === 'even') {
      select(numbers.filter((number) => number % 2 === (mode === 'odd' ? 1 : 0)))
    } else {
      const id = ++selectionRequest
      loadingOrientation.value = true
      try {
        if (!orientations) {
          const data = await preview({ orientationsOnly: true }, () => id === selectionRequest)
          if (id !== selectionRequest || !data) return
          if (data.sourceSignature !== sourceSignature.value) throw new Error('源文件已变化，请重新载入后再编辑')
          orientations = { landscape: new Set(data.landscape), square: new Set(data.square) }
        }
        const chosen = pages.value.filter(({ originalPage, rotateBy }) => {
          const rotated = rotateBy % 180 !== 0 && !orientations.square.has(originalPage)
          const landscape = orientations.landscape.has(originalPage) !== rotated
          return (mode === 'landscape') === landscape
        })
        select(pageNumbers(chosen))
      } catch (error) {
        if (id === selectionRequest) ElMessage.error(error.message)
        return
      } finally {
        if (id === selectionRequest) loadingOrientation.value = false
      }
    }
    if (!selected.value.length) ElMessage.info('当前文档没有符合条件的页面')
  }

  // Immutable page objects are shared by history entries. Large documents keep
  // fewer snapshots so undo does not duplicate every page on every rotation.
  const snapshot = () => ({ pages: pages.value, selected: selected.value, index: pageIndex.value })
  const apply = (state) => {
    pages.value = state.pages
    select(state.selected)
    pageIndex.value = Math.max(1, Math.min(state.index, Math.ceil(state.pages.length / pageSize)))
  }
  const commit = (next, selection = selected.value, index = pageIndex.value) => {
    if (!next.length) return ElMessage.warning('至少保留一页')
    const limit = Math.max(2, Math.min(100, Math.floor(150000 / sourceCount.value)))
    undoStack.value = [...undoStack.value, snapshot()].slice(-limit)
    redoStack.value = []
    apply({ pages: next, selected: selection, index })
  }
  const transfer = (from, to) => {
    if (!from.value.length) return
    to.value = [...to.value, snapshot()]
    apply(from.value[from.value.length - 1])
    from.value = from.value.slice(0, -1)
  }
  const remove = (numbers) => {
    const removing = new Set(numbers)
    commit(
      pages.value.filter((page) => !removing.has(page.originalPage)),
      selected.value.filter((number) => !removing.has(number))
    )
  }
  const rotate = (numbers, angle = 90) => {
    const rotating = new Set(numbers)
    commit(pages.value.map((page) => (rotating.has(page.originalPage) ? { ...page, rotateBy: (page.rotateBy + angle + 360) % 360 } : page)))
  }
  const move = (from, offset) => {
    const to = from + offset
    if (from < 0 || !offset || to < 0 || to >= pages.value.length) return
    const next = [...pages.value]
    next.splice(to, 0, next.splice(from, 1)[0])
    commit(next, selected.value, Math.floor(to / pageSize) + 1)
  }
  const moveSelected = () => {
    const moving = pages.value.filter((page) => selectedSet.value.has(page.originalPage))
    const remaining = pages.value.filter((page) => !selectedSet.value.has(page.originalPage))
    const index = Math.max(0, Math.min(remaining.length, (moveTarget.value || 1) - 1))
    const next = remaining.slice(0, index).concat(moving, remaining.slice(index))
    commit(next, selected.value, Math.floor(index / pageSize) + 1)
  }
  const drop = (index) => {
    const from = pages.value.findIndex((page) => page.originalPage === dragPage.value)
    dragPage.value = null
    move(from, index - from)
  }
  return {
    sourceSignature,
    sourceCount,
    pages,
    thumbnails,
    pageIndex,
    pageSize,
    firstIndex,
    visiblePages,
    loading,
    loadingThumbs,
    loadingOrientation,
    previewError,
    loadPages,
    loadVisible,
    range,
    selected,
    selectedSet,
    selectRange,
    selectPreset,
    toggle,
    canUndo: computed(() => undoStack.value.length > 0),
    canRedo: computed(() => redoStack.value.length > 0),
    undo: () => transfer(undoStack, redoStack),
    redo: () => transfer(redoStack, undoStack),
    restore: () => commit(originalOrder(sourceCount.value), [], 1),
    reverse: () => commit([...pages.value].reverse(), selected.value, 1),
    remove,
    rotate,
    move,
    moveTarget,
    moveSelected,
    dragPage,
    drop
  }
}
