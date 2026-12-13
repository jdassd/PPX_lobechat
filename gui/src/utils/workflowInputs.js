// Project the variable references actually used by enabled steps into the run
// form. A step's visibility rules reference sibling parameters, not run keys.
const reference = /^\{\{\s*input\.([\p{L}\p{N}_-]+)\s*\}\}$/u
const expression = /\{\{\s*input\.([\p{L}\p{N}_-]+)((?:\.[\p{L}\p{N}_-]+)*)\s*\}\}/gu
export const manualField = (field) => field.type === 'password' || field.name === 'redactText'
const isPrivate = (key) => /password|passwd|secret|token|cookie|authorization|api[_-]?key|redactText|reviewedPages/i.test(key)

export function inputFieldsForSteps(steps, descriptor) {
  const fields = new Map()
  const add = (name, field, exact = true) => {
    if (!name || isPrivate(name) || ['__proto__', 'constructor', 'prototype'].includes(name)) return
    const current = fields.get(name)
    if (current && (!exact || current.type === field.type)) {
      if (field.required) current.required = true
      return
    }
    fields.set(name, { ...field, name, label: field.label + ' · ' + name, when: undefined, advanced: false, legacy: false })
  }
  const visit = (value, field, depth = 0) => {
    if (depth > 12 || manualField(field)) return
    if (typeof value === 'string') {
      const name = reference.exec(value)?.[1]
      if (name) add(name, field)
      else
        for (const [, key, nested] of value.matchAll(expression)) {
          add(key, { type: nested ? 'json' : 'text', label: field.label }, false)
        }
      return
    }
    if (Array.isArray(value)) {
      value.forEach((entry, index) => {
        const kind = field.type === 'directories' ? 'directory' : ['tables', 'files', 'paths'].includes(field.type) ? 'file' : 'text'
        visit(entry, { type: kind, label: field.label + ' ' + (index + 1), required: true }, depth + 1)
      })
    } else if (value && typeof value === 'object') {
      for (const [key, child] of Object.entries(value)) {
        if (isPrivate(key)) continue
        const member = field.fields?.find((item) => item.name === key)
        const type = key === 'path' ? 'file' : key === 'headerRow' ? 'number' : key === 'fieldMapping' ? 'mapping' : 'text'
        visit(child, member || { type, label: field.label + (key === 'path' ? '' : ' · ' + key), required: key === 'path' }, depth + 1)
      }
    }
  }
  for (const step of steps || []) {
    if (step.enabled === false) continue
    let args = step.args || {}
    try {
      if (step.argsText) args = JSON.parse(step.argsText)
    } catch {
      continue
    }
    if (!args || Array.isArray(args) || typeof args !== 'object') continue
    const definitions = descriptor(step.method)?.fields || []
    for (const [key, value] of Object.entries(args)) {
      if (isPrivate(key)) continue
      const field = definitions.find((entry) => entry.name === key) || { type: 'text', name: key, label: key }
      const required = field.required || (key === 'keyword' && args.requireKeyword === true)
      visit(value, { ...field, required, default: field.initial ?? field.default })
    }
  }
  return [...fields.values()]
}

// Match the values visible in the editor. A workflow with an unchecked boolean
// should receive false, even if the user never touched that control.
export function withInputDefaults(fields, supplied) {
  const values = { ...supplied }
  for (const field of fields) {
    if (Object.prototype.hasOwnProperty.call(values, field.name)) continue
    if (field.default != null) values[field.name] = field.default
    else if (!field.required && field.type === 'boolean') values[field.name] = false
  }
  return values
}
