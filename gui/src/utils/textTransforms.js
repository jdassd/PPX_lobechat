import { ref, shallowRef, watch } from 'vue'

import { callApi } from './pyapi'

// Interactive text previews must keep the full value, including large strings,
// outside the persisted task log. Workflows still use the same operation IDs.
export function useTextOperation(method, options) {
  const loading = ref(false)
  const result = shallowRef(null)
  const error = shallowRef(null)
  let version = 0

  watch(
    options,
    () => {
      version++
      result.value = null
      error.value = null
    },
    { deep: true, flush: 'sync' }
  )

  async function execute() {
    if (loading.value) return
    const request = version
    loading.value = true
    error.value = null
    result.value = null
    try {
      const response = await callApi(method, { ...options(), dryRun: true })
      if (request !== version) return
      if (response.ok) result.value = response.data
      else error.value = { message: response.message || '处理失败', offset: response.data?.offset }
    } catch (reason) {
      if (request === version) error.value = { message: reason.message || '处理失败' }
    } finally {
      loading.value = false
    }
  }

  return { execute, loading, result, error }
}

export function textSummary(text) {
  if (!text) return '0 字符'
  let characters = 0
  // Match Python splitlines: a final line ending closes the current line.
  let lines = 0
  let ended = false
  let prior = ''
  for (const char of text) {
    const code = char.codePointAt(0)
    ended = (code >= 10 && code <= 13) || (code >= 28 && code <= 30) || [133, 8232, 8233].includes(code)
    if (ended && !(char === '\n' && prior === '\r')) lines++
    characters++
    prior = char
  }
  if (!ended) lines++
  return characters.toLocaleString() + ' 字符 · ' + lines.toLocaleString() + ' 行'
}
