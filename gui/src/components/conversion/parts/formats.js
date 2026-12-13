const formatLabels = {
  jpg: 'JPG 图片',
  png: 'PNG 图片',
  bmp: 'BMP 图片',
  webp: 'WebP 图片',
  avif: 'AVIF 图片',
  tiff: 'TIFF 图片',
  gif: 'GIF 动图',
  pdf: 'PDF 文档',
  docx: 'Word 文档',
  xlsx: 'Excel 工作簿',
  pptx: 'PowerPoint 演示',
  txt: '纯文本',
  md: 'Markdown',
  html: 'HTML 网页',
  json: 'JSON 数据',
  csv: 'CSV 表格',
  epub: 'EPUB 电子书',
  zip: 'ZIP 压缩包',
  mp4: 'MP4 视频',
  mov: 'MOV 视频',
  mkv: 'MKV 视频',
  webm: 'WebM 视频',
  mp3: 'MP3 音频',
  wav: 'WAV 音频',
  flac: 'FLAC 音频',
  m4a: 'M4A 音频',
  ogg: 'OGG 音频',
  aac: 'AAC 音频',
  opus: 'OPUS 音频',
  wma: 'WMA 音频'
}

export const labelFor = (value) => formatLabels[value] || String(value || '').toUpperCase() || '未设置'

export function localTargets(engine, extension) {
  if (extension === 'pdf') return engine.pdfTargets
  if (engine.officePdfInputs.includes(extension)) return ['pdf']
  const targets = engine.nativeImages?.[extension]
  return Array.isArray(targets) ? targets : []
}

const slides = new Set(['ppt', 'pptx', 'odp', 'dps', 'dpt'])

// FlyingMouse 的目标参数表示单页内容。桌面工具实际收到的是整份归档。
export const isPageArchive = (source, target) => (source === 'pdf' && ['png', 'jpg', 'pdf'].includes(target)) || (slides.has(source) && ['jpg', 'png'].includes(target))

export function outputLabel(target, extensions) {
  const sources = Array.isArray(extensions) ? extensions : [extensions]
  if (!sources.some((ext) => isPageArchive(ext, target))) return labelFor(target)
  if (sources.some((ext) => !isPageArchive(ext, target))) return labelFor(target) + '（部分为 ZIP）'
  return target === 'pdf' ? '逐页拆分 PDF（ZIP）' : labelFor(target) + '（逐页 ZIP）'
}

const targetAliases = { jpeg: 'jpg', markdown: 'md', htm: 'html', tif: 'tiff' }
export const normalizeTarget = (target) => {
  const value = String(target || '')
    .trim()
    .toLowerCase()
    .replace(/^\.+/, '')
  return Object.prototype.hasOwnProperty.call(targetAliases, value) ? targetAliases[value] : value
}

export function conversionOutputs(data) {
  const assets = new Map((data.outputAssets || []).filter((asset) => asset?.path).map((asset) => [asset.path, asset]))
  // A stopped worker may have published files and per-file receipts before
  // it had a chance to return the batch summary. Only show published paths.
  if (!data.outputs?.length && assets.size) {
    for (const row of data.itemResults || []) {
      if (row?.status !== 'success') continue
      const details = row.outputDetails?.length ? row.outputDetails : row.outputAssets || row.outputs || []
      for (const detail of details) {
        const path = typeof detail === 'string' ? detail : detail?.path
        const asset = assets.get(path)
        if (asset) assets.set(path, { input: row.input, targetFormat: row.targetFormat, engine: row.engine, ...(typeof detail === 'object' ? detail : {}), ...asset })
      }
    }
  }
  const rows = data.outputs?.length ? data.outputs : data.files?.length ? data.files : [...assets.values()]
  if (!Array.isArray(rows)) return []
  return rows
    .map((item) => (typeof item === 'string' ? { path: item } : item))
    .filter((item) => item?.path)
    .map((item) => {
      const result = { ...item, ...assets.get(item.path), sourceTaskId: data.taskId || '' }
      const messages = result.warningMessages || result.warnings
      result.warnings = Array.isArray(messages) ? messages.filter((value) => typeof value === 'string' && value) : []
      return result
    })
}
