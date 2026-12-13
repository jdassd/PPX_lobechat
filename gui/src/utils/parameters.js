// The same field policy applies to auto-saved parameters and named presets.
// Source selections, generated data and secrets belong to the live draft only.
const PRIVATE = /redactText|password|passwd|secret|token|cookie|authorization|api.?key|^locked$|^(url|selector|container|linkField|query|exclude|content|text|input|left|right)$|^.*(?:watermark|top|middle|bottom)Text$/i
const SOURCES = /file(Path|s|List)$|^(file|archiveFile|watermarkImage|texturePath|font(?:Chinese|Latin)?Path|directory|directories|sourceDir|source|inputItems|items|tables|reviewedPages|fields|rules|targets|targetsByFile|origin|inputOrigins|inputOriginWarnings|sourceTaskId)$/i
const RUNTIME = /headerSignature|mergeSignatures|sourceSignature|sourceVersion|preview|result|output$|outputs$|generated|loading|busy|logs|schema$|schemaText|sheets|^groups$|summary|profiles|operations|skipped|history|dataUrl|base64|^(failures|batches|stats|imageWidth|imageHeight|jsonPath|combinedPath|rowCount|sample)$/i
const validScalar = (value) => {
  if (typeof value === 'number') return Number.isFinite(value)
  if (typeof value === 'boolean') return true
  return typeof value === 'string' && value.length < 4096 && !/^(?:data:|blob:)|\[(REDACTED|DEPTH_LIMIT|TRUNCATED)\]/i.test(value)
}

const reservedKey = (key) => ['__proto__', 'constructor', 'prototype'].includes(key)
const validColumn = (value) => typeof value === 'string' && Boolean(value.trim()) && validScalar(value)

// Excel column names are data, so header labels such as “file” and “output”
// must not be interpreted as draft properties or recursively applied to objects.
function columnMap(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return
  const pairs = Object.entries(value)
  if (pairs.length > 16384 || pairs.some(([left, right]) => reservedKey(left) || !validColumn(left) || (right !== '' && !validColumn(right)))) return
  return Object.fromEntries(pairs)
}
function sortCriteria(value) {
  if (!Array.isArray(value) || value.length > 64 || !value.every((row) => validColumn(row?.field) && ['asc', 'desc'].includes(row.order))) return
  return value.map(({ field, order }) => ({ field, order }))
}

export function safeConfiguration(value, depth = 0) {
  if (depth > 5 || !value || typeof value !== 'object' || Array.isArray(value)) return {}
  const output = {}
  for (const [key, item] of Object.entries(value)) {
    if (reservedKey(key) || PRIVATE.test(key) || SOURCES.test(key) || RUNTIME.test(key)) continue
    if (key === 'sortLevels' || key === 'fieldMapping') {
      const normalized = key === 'sortLevels' ? sortCriteria(item) : columnMap(item)
      if (normalized) output[key] = normalized
      continue
    }
    if (['keyColumns', 'compareColumns', 'deduplicateColumns', 'columns'].includes(key) && Array.isArray(item)) {
      if (item.length <= 16384 && item.every(validColumn)) output[key] = [...item]
      continue
    }
    if (validScalar(item)) output[key] = item
    else if (Array.isArray(item) && item.length <= 128 && item.every(validScalar)) output[key] = [...item]
    else if (item && typeof item === 'object' && !Array.isArray(item)) {
      const nested = safeConfiguration(item, depth + 1)
      if (Object.keys(nested).length) output[key] = nested
    }
  }
  return output
}

export const staticImageDefaults = Object.freeze({
  staticImageMode: 'auto',
  staticImageQuality: 90,
  staticWebpLossless: false,
  staticImageBackground: '#FFFFFF'
})

function mergeParameters(target, saved) {
  // A preset made before multi-level sorting / explicit mappings represents
  // a single sort field and automatic column pairing, even in a reused draft.
  if (Object.prototype.hasOwnProperty.call(saved, 'sortBy') && !Object.prototype.hasOwnProperty.call(saved, 'sortLevels') && Array.isArray(target.sortLevels)) target.sortLevels = []
  if (Object.prototype.hasOwnProperty.call(saved, 'keyColumns') && !Object.prototype.hasOwnProperty.call(saved, 'fieldMapping') && Object.prototype.hasOwnProperty.call(target, 'fieldMapping')) target.fieldMapping = {}
  if (Object.prototype.hasOwnProperty.call(saved, 'perPage') && !Object.prototype.hasOwnProperty.call(saved, 'paperQuality') && Object.prototype.hasOwnProperty.call(target, 'paperQuality')) target.paperQuality = 'standard'
  if (Object.prototype.hasOwnProperty.call(saved, 'pdfWordMode') && !Object.prototype.hasOwnProperty.call(saved, 'pdfOcrForce') && Object.prototype.hasOwnProperty.call(target, 'pdfOcrForce')) target.pdfOcrForce = false
  if (Object.prototype.hasOwnProperty.call(saved, 'targetScope')) {
    // A legacy conversion preset used a white matte and quality 90. Do not
    // let an earlier draft silently change its output.
    for (const [name, value] of Object.entries(staticImageDefaults)) {
      if (Object.prototype.hasOwnProperty.call(target, name) && !Object.prototype.hasOwnProperty.call(saved, name)) target[name] = value
    }
  }
  for (const [key, value] of Object.entries(saved)) {
    if (!Object.prototype.hasOwnProperty.call(target, key)) continue
    const current = target[key]
    if (Array.isArray(value)) {
      if (Array.isArray(current)) target[key] = [...value]
    } else if (value && typeof value === 'object') {
      if (!current || typeof current !== 'object' || Array.isArray(current)) continue
      if (key === 'targetsByExtension') {
        target[key] = Object.fromEntries(Object.entries(value).filter(([ext, format]) => /^[a-z0-9.]{1,20}$/i.test(ext) && typeof format === 'string' && /^[a-z0-9._+-]{1,32}$/i.test(format)))
      } else if (key === 'fieldMapping') target[key] = { ...value }
      else mergeParameters(current, value)
    } else if (typeof current === typeof value) target[key] = value
  }
  return target
}

export const applyConfiguration = (target, saved) => mergeParameters(target, safeConfiguration(saved))

export function readPresets(raw) {
  const list = JSON.parse(raw || '[]')
  if (!Array.isArray(list)) throw new Error('预设列表格式无效')
  return list.filter((item) => typeof item?.name === 'string' && item.value && typeof item.value === 'object').map((item) => ({ name: item.name, value: safeConfiguration(item.value) }))
}

// Sanitize preferences written by earlier versions before copying them into
// a new archive or applying restored values. Leave the older source untouched.
export function preferenceValue(key, raw) {
  if (typeof raw !== 'string') return null
  if (key.startsWith('ppx-workspace-v1:')) return JSON.stringify(safeConfiguration(JSON.parse(raw)))
  if (key.startsWith('ppx-presets:')) return JSON.stringify(readPresets(raw))
  return raw
}
