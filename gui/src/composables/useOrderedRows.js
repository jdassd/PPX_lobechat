import { computed, ref, watch } from 'vue'

// The page follows a moved / inserted row, including moves across page boundaries.
export function useOrderedRows(props, emit, pageSize = 8) {
  const page = ref(1)
  const start = computed(() => (page.value - 1) * pageSize)
  const entries = computed(() => props.modelValue.slice(start.value, start.value + pageSize).map((item, offset) => ({ item, index: start.value + offset })))
  watch(
    () => props.modelValue.length,
    (length) => {
      page.value = Math.max(1, Math.min(page.value, Math.ceil(length / pageSize)))
    }
  )
  function replace(index, item) {
    if (props.disabled || index < 0 || index >= props.modelValue.length) return
    const next = [...props.modelValue]
    next[index] = item
    emit('update:modelValue', next)
  }
  function move(index, delta) {
    if (props.disabled) return
    const target = index + delta
    if (target < 0 || target >= props.modelValue.length) return
    const next = [...props.modelValue]
    const [item] = next.splice(index, 1)
    if (delta) next.splice(target, 0, item)
    page.value = Math.floor(target / pageSize) + 1
    emit('update:modelValue', next)
  }
  function append(item) {
    if (props.disabled) return
    page.value = Math.floor(props.modelValue.length / pageSize) + 1
    emit('update:modelValue', [...props.modelValue, item])
  }
  return { page, pageSize, entries, replace, move, append }
}
