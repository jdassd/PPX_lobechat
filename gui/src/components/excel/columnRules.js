import { fileIdentity } from '@/utils/workspace'

export const defaultSort = () => ({ sortBy: '', sortOrder: 'asc', sortLevels: [] })

export const sortOptions = (form) => ({
  sortBy: form.sortBy || '',
  sortOrder: form.sortOrder || 'asc',
  sortLevels: form.sortLevels.map(({ field, order }) => ({ field, order }))
})

export const sortLevels = (form) => [{ field: form.sortBy || '', order: form.sortOrder || 'asc' }, ...(form.sortLevels || [])]

export function sortSummary(form) {
  if (!form?.sortBy) return '未设置'
  return sortLevels(form)
    .map(({ field, order }) => field + (order === 'desc' ? ' 降序' : ' 升序'))
    .join(' → ')
}

// A preset may arrive before its files. Keep the requested names until the
// user changes them, and validate against the current output columns.
export function columnIssue(columns, sort, deduplication) {
  if (!columns.length) return ''
  const available = new Set(columns)
  if (sort.groupBy && !available.has(sort.groupBy)) return '当前表头没有分组字段“' + sort.groupBy + '”，请重新选择或清除分组。'
  const missing = deduplication.deduplicateColumns.filter((column) => !available.has(column))
  if (missing.length) return '当前表头缺少去重字段 ' + missing.join('、') + '，请调整去重范围。'
  if (!sort.sortBy && !sort.sortLevels.length) return ''
  const used = new Set()
  for (const [position, { field, order }] of sortLevels(sort).entries()) {
    if (!available.has(field)) return '第 ' + (position + 1) + ' 级排序字段“' + field + '”不在当前表头中，请重新选择或移除。'
    if (used.has(field)) return '排序字段“' + field + '”重复，请调整排序顺序。'
    if (!['asc', 'desc'].includes(order)) return '请选择“' + field + '”的排序方向。'
    used.add(field)
  }
  return ''
}

export const sourceField = (item, name, union) => (!union && Object.prototype.hasOwnProperty.call(item.fieldMapping, name) ? item.fieldMapping[name] : name)

export const tableIdentity = (table) => fileIdentity(table.path) + '\n' + table.sheet

export function tableIssue(tables, columns, union = false, main = null) {
  const selected = new Set(main ? [tableIdentity(main)] : [])
  for (const [index, table] of tables.entries()) {
    const label = '第 ' + (index + 1) + ' 张分表'
    if (table.error) return label + '的表头读取失败，请检查工作表和表头行。'
    if (table.reading || !table.columns.length) return '正在读取分表表头，请稍候。'
    const identity = tableIdentity(table)
    if (selected.has(identity)) return label + '与已选工作表重复，请更换或移除。'
    selected.add(identity)
    if (union) continue
    const available = new Set(table.columns)
    const missing = columns.filter((column) => !available.has(sourceField(table, column)))
    if (missing.length) return label + '缺少 ' + missing.length + ' 个对应字段，请展开该表设置来源。'
  }
  return ''
}

// Keep manual pairs ahead of same-name matches, as in excel_compare.py.
// Invalid pairs remain visible until the user repairs or removes them.
export function comparisonColumns(base, other, form) {
  const left = new Set(base)
  const right = new Set(other)
  const targets = new Map()
  const invalid = new Map()
  const mapping = Object.entries(form.fieldMapping)
  for (const [, target] of mapping) {
    if (target) targets.set(target, (targets.get(target) || 0) + 1)
  }
  for (const [column, target] of mapping) {
    if (!left.has(column)) invalid.set(column, '主表缺少“' + column + '”')
    else if (target && !right.has(target)) invalid.set(column, '对照表缺少“' + target + '”')
    else if (targets.get(target) > 1) invalid.set(column, '对照表字段“' + target + '”对应多列')
  }
  const pairs = base.map((column) => {
    const explicit = Object.prototype.hasOwnProperty.call(form.fieldMapping, column)
    const target = explicit ? form.fieldMapping[column] : right.has(column) && !targets.has(column) ? column : ''
    return { column, target, explicit, issue: invalid.get(column) }
  })
  const available = pairs.filter(({ target, issue }) => target && !issue)
  const valid = new Set(available.map((row) => row.column))
  const keys = new Set(form.keyColumns)
  const used = new Set(available.map((row) => row.target))
  const fields = available.filter(({ column }) => !keys.has(column))
  const problems = [...new Set(invalid.values())]
  const missingKeys = form.keyColumns.filter((column) => !valid.has(column))
  const missingFields = form.compareColumns.filter((column) => !valid.has(column))
  const overlapping = form.compareColumns.filter((column) => keys.has(column))
  if (missingKeys.length) problems.push('主键缺失或未对应 ' + missingKeys.join('、'))
  if (missingFields.length) problems.push('比对字段缺失或未对应 ' + missingFields.join('、'))
  if (overlapping.length) problems.push('同时被选为主键和比对字段 ' + overlapping.join('、'))
  return {
    pairs,
    available,
    fields,
    targets,
    invalid,
    problems,
    unmatchedRight: other.filter((column) => !used.has(column))
  }
}
