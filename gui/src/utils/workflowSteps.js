// Match api/core/workflow_bindings.py. References occur in JSON values,
// never in object keys. Moving a step keeps its original id.
const reference = /\{\{\s*steps\.([\p{L}\p{N}_-]+)(?:\.[\p{L}\p{N}_-]+)*\s*\}\}/gu

export function nextStepId(steps) {
  const existing = new Set(steps.map((step) => step.id))
  let index = steps.length + 1
  while (existing.has('step-' + index)) index++
  return 'step-' + index
}

function mapValues(value, edit) {
  if (Array.isArray(value)) return value.map((item) => mapValues(item, edit))
  if (value && typeof value === 'object') {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, mapValues(item, edit)]))
  }
  return typeof value === 'string' ? edit(value) : value
}

function parsed(step) {
  try {
    return JSON.parse(step.argsText || '{}')
  } catch {
    throw new Error('请先修正“' + (step.name || step.id) + '”的 JSON 参数')
  }
}

export function referencedSteps(step) {
  const sources = new Set()
  mapValues(parsed(step), (text) => {
    for (const match of text.matchAll(reference)) sources.add(match[1])
    return text
  })
  return sources
}

export function validateOrder(steps) {
  const prior = new Set()
  for (const step of steps) {
    if (step.enabled === false) continue
    for (const source of referencedSteps(step)) {
      if (!prior.has(source)) throw new Error('“' + (step.name || step.id) + '”引用了 ' + source + '，请先启用来源步骤并将其放在前面')
    }
    prior.add(step.id)
  }
}

export function renameStep(steps, step, requested) {
  const id = requested.trim()
  if (id === step.id) return
  if (!/^(?!-)[A-Za-z0-9_-]{1,80}$/.test(id) || id.endsWith('-')) throw new Error('步骤 ID 只能使用字母、数字、下划线和内部短横线，最多 80 个字符')
  if (steps.some((item) => item.id === id)) throw new Error('步骤 ID 已被使用')
  const changed = []
  for (const item of steps) {
    let edited = false
    const args = mapValues(parsed(item), (text) =>
      text.replace(reference, (expression, source) => {
        if (source !== step.id) return expression
        edited = true
        return expression.replace('steps.' + source, 'steps.' + id)
      })
    )
    if (edited) changed.push([item, JSON.stringify(args, null, 2)])
  }
  for (const [item, text] of changed) item.argsText = text
  step.id = id
}

export const triggerLabel = (raw) => {
  const [source, kind] = String(raw || '').split(':')
  if (source === 'manual') return kind === 'watch' ? '手动触发监听' : kind === 'schedule' ? '手动触发定时任务' : '手动运行'
  return { schedule: '周期任务', watch: '目录监听' }[source] || raw || '未记录'
}
