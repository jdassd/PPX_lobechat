// One explicit direction may cover the legacy and the modern Office extension.
// Only stable ids are kept in history. File names and options stay in the panel.
export const conversionDirections = [
  ['pdf', 'docx', 'PDF 转 Word', ['docx', 'doc', 'word']],
  ['docx', 'pdf', 'Word 转 PDF', ['word', 'doc', 'docx'], ['docx', 'doc', 'wps', 'odt', 'rtf']],
  ['pdf', 'xlsx', 'PDF 转 Excel', ['xlsx', 'xls', 'excel', '表格']],
  ['xlsx', 'pdf', 'Excel 转 PDF', ['excel', 'xls', 'xlsx', '表格'], ['xlsx', 'xls', 'xlsm', 'et', 'ods']],
  ['pptx', 'pdf', 'PPT 转 PDF', ['ppt', 'pptx', 'powerpoint', '演示文稿'], ['pptx', 'ppt', 'dps', 'odp']],
  ['pdf', 'png', 'PDF 转 PNG', ['png', '图片', '图像']],
  ['pdf', 'jpg', 'PDF 转 JPG', ['jpg', 'jpeg']]
].map(([source, target, label, aliases, sources = [source]]) => ({
  id: source + '-' + target,
  source,
  target,
  label,
  sources,
  keywords: aliases.map((alias) => (source === 'pdf' ? 'pdf转' + alias : alias + '转pdf'))
}))

export const directionById = (id) => id && conversionDirections.find((item) => item.id === id)
export const directionFor = (source, target) => conversionDirections.find((item) => item.source === source && item.target === target) || { source, target, sources: [source] }
