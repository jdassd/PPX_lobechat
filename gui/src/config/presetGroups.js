import { featureById } from './tools'

// These are persisted keys, not component names: changing one needs an alias.
// Relating them to a specific route avoids applying a PDF or Excel preset to
// whichever sibling component happened to mount first.
const panels = {
  conversion: { universal: 'UniversalConvert' },
  image: { compress: 'Compress', crop: 'Crop', watermark: 'Watermark', rotate: 'RotateFlip', concat: 'Concat', rename: 'BatchRename' },
  pdf: { scan: 'Scan', compress: 'Compress', merge: 'Merge', split: 'Split', cut: 'Cut', text: 'ExtractText', images: 'ExtractImages', pages: 'PageWorkbench', security: 'Security', caj: 'Caj' },
  word: { split: 'Split', cut: 'Cut', merge: 'Merge', replace: 'Replace' },
  excel: { compare: 'Compare', profile: 'Profile', split: 'Split' },
  file: { search: 'Search', classify: 'Classify', copy: 'Copy', delete: 'Delete', recycle: 'Recycle', rename: 'Rename', dedup: 'Dedup' },
  text: { json: 'Json', transform: 'Transform', dedup: 'Dedup', diff: 'Diff', jwt: 'Jwt' },
  video: { compress: 'Compress', cut: 'Cut', audio: 'Audio', concat: 'Concat' }
}

export function groupsForFeature(tool, feature) {
  const label = featureById(tool, feature)?.label
  if (tool === 'seal') return [{ key: 'seal/SealTool/state', label: '印章样式' }]
  if (tool === 'webauto')
    return [
      { key: 'webauto/WebAutoTool/config', label: '采集范围与翻页选项' },
      { key: 'webauto/WebAutoTool/exportCfg', label: '导出格式与位置' }
    ]
  if (!label) return []
  if (tool === 'conversion' && ['images-pdf', 'merge-pdf'].includes(feature)) {
    const prefix = 'conversion/parts/PdfBatchPanel/'
    return [{ key: prefix + feature, legacy: prefix + 'form', label }]
  }
  if (tool === 'document') return [{ key: 'document/DocumentTool/' + feature + 'Form', label }]
  if (feature === 'ocr') return [{ key: tool + '/ocr/form', label }]
  if (tool === 'file' && feature === 'archive')
    return [
      { key: 'file/parts/ArchivePanel/archive', label: '打包压缩' },
      { key: 'file/parts/ArchivePanel/extract', label: '解压归档' }
    ]
  const groups = []
  const component = panels[tool]?.[feature]
  if (component) {
    const suffix = ['file', 'text'].includes(tool) ? 'state' : 'form'
    groups.push({ key: tool + '/parts/' + component + 'Panel/' + suffix, label })
  }
  if (tool === 'excel' && feature !== 'compare') {
    if (['process', 'merge'].includes(feature)) {
      groups.push({ key: 'excel/ExcelTool/state', scope: feature, label })
    }
    groups.push({ key: 'excel/options', label: 'Excel 读取与清洗选项' })
  }
  return groups
}
