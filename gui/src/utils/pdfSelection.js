// Mirror the one-based PDF ranges accepted by api.core.pdf_pages. Keep
// ranges compact while typing and never expand against an unknown page count.
export function parseSelection(text, total) {
  const raw = String(text || '').trim()
  if (!raw) return { ranges: [], error: '', all: true }
  const ranges = []
  for (const item of raw.split(/[,，;；\r\n]+/)) {
    if (!item.trim()) continue
    const match = /^(\d+)(?:\s*[-–—]\s*(\d+))?$/.exec(item.trim())
    const first = Number(match?.[1])
    const last = Number(match?.[2] || first)
    if (!Number.isSafeInteger(first) || !Number.isSafeInteger(last) || Math.min(first, last) < 1) return { error: '请填写从 1 开始的页码，例如 1-3,5' }
    if (total && Math.max(first, last) > total) return { error: '指定页码超出文档的 ' + total + ' 页范围' }
    ranges.push([Math.min(first, last), Math.max(first, last)])
  }
  return ranges.length ? { ranges, error: '', all: false } : { error: '请填写有效页码，或清空后转换全部页' }
}

// Build a unique, ordered sequence only inside the open thumbnail picker.
export function selectedNumbers(selection, total) {
  if (selection.error || !total) return []
  if (selection.all) return Array.from({ length: total }, (_, index) => index + 1)
  const numbers = new Set()
  for (const [first, last] of selection.ranges) {
    for (let n = first; n <= last && numbers.size < total; n++) numbers.add(n)
  }
  return [...numbers]
}

export function compactSelection(numbers) {
  const ranges = []
  for (const number of numbers) {
    const last = ranges[ranges.length - 1]
    if (last && last[1] + 1 === number) last[1] = number
    else ranges.push([number, number])
  }
  return ranges.map(([start, end]) => (start === end ? String(start) : start + '-' + end)).join(',')
}
