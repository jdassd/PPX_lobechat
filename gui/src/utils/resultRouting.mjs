import { fileIdentity } from './inputOrigins.mjs'

// Keep chooser filters and handoff eligibility in sync across home and results.
export const IMAGE_EXTENSIONS = ['png', 'apng', 'jpg', 'jpeg', 'jpe', 'jfif', 'webp', 'bmp', 'dib', 'tif', 'tiff', 'gif', 'avif', 'avifs', 'ico', 'icns', 'tga', 'icb', 'vda', 'vst', 'qoi', 'ppm', 'pnm', 'pbm', 'pgm', 'pfm', 'jp2', 'j2k', 'j2c', 'jpc', 'jpf', 'jpx']
export const PDF_IMAGE_EXTENSIONS = ['jpg', 'jpeg', 'png', 'webp', 'gif', 'avif', 'tif', 'tiff', 'bmp', 'heic', 'heif', 'ico', 'tga', 'cr2', 'cr3', 'crw', 'nef', 'arw', 'dng', 'raf', 'rw2', 'orf', 'pef', 'srw', '3fr', 'erf', 'fff', 'iiq', 'kdc', 'mef', 'mrw', 'x3f']
export const PRINTABLE_IMAGE_EXTENSIONS = [...new Set([...PDF_IMAGE_EXTENSIONS, ...IMAGE_EXTENSIONS])]
export const CONVERSION_EXTENSIONS = [...PDF_IMAGE_EXTENSIONS, 'jpe', 'jfif', 'jp2', 'j2k', 'j2c', 'jpc', 'qoi', 'txt', 'md', 'markdown', 'htm', 'log', 'yml', 'html', 'json', 'csv', 'xml', 'yaml', 'epub', 'mobi', 'doc', 'docx', 'odt', 'rtf', 'wps', 'wpt', 'wpd', 'ofd', 'xls', 'xlsx', 'xlsm', 'ods', 'tsv', 'et', 'ett', 'ppt', 'pptx', 'odp', 'dps', 'dpt', 'pdf', 'mp3', 'wav', 'flac', 'm4a', 'aac', 'ogg', 'opus', 'wma', 'mp4', 'mov', 'mkv', 'webm', 'avi', 'm4v', 'wmv', 'flv', 'zip']
const VIDEO_EXTENSIONS = ['mp4', 'mov', 'avi', 'mkv', 'webm']
const OCR_IMAGES = ['png', 'jpg', 'jpeg', 'webp', 'bmp', 'tif', 'tiff']
const WORKBOOKS = ['xlsx', 'xlsm', 'xltx', 'xltm']
const single = { maximumAssets: 1 }
const multiple = { minimumAssets: 2 }
const route = (id, label, description, extensions, capability, dependency) => {
  const [tool, feature] = id.split('/')
  return { id, tool, feature, label, description, extensions, capability, dependency }
}

// Within equally specific routes, keep the most common action first.
export const RESULT_ROUTES = [
  route('image/compress', '压缩图片', '批量压缩图片，保留原文件。', IMAGE_EXTENSIONS),
  route('image/watermark', '添加图片水印', '批量为图片添加文字或图片水印。', IMAGE_EXTENSIONS),
  route('image/rotate', '旋转图片', '批量旋转或翻转图片。', IMAGE_EXTENSIONS),
  route('image/crop', '裁剪图片', '选取图片区域并另存副本。', IMAGE_EXTENSIONS, single),
  route('image/concat', '拼接图片', '按当前顺序生成长图或网格。', IMAGE_EXTENSIONS, multiple),
  route('image/rename', '图片批量命名', '先预演，再确认更名或创建副本。', IMAGE_EXTENSIONS),
  route('image/ocr', '图片 OCR', '识别图片中的文字。', OCR_IMAGES, single, 'ocr'),
  route('conversion/images-pdf', '图片合成 PDF', '按当前顺序装订，或按纸张尺寸排版多张图片。', PRINTABLE_IMAGE_EXTENSIONS),
  route('pdf/compress', '压缩 PDF', '减小单份 PDF 的文件体积。', ['pdf'], single),
  route('pdf/pages', '整理 PDF 页面', '查看缩略图、调序、旋转或提取页面。', ['pdf'], single),
  route('pdf/ocr', 'PDF OCR', '识别扫描件中的文字。', ['pdf'], single, 'ocr'),
  route('pdf/merge', '合并 PDF', '按队列合并，可为每份文件指定页码。', ['pdf'], multiple),
  // The PDF workbench can already merge whole documents. Keep the other
  // engine addressable by its original id without listing a second merge.
  { ...route('conversion/merge-pdf', '转换引擎合并 PDF', '使用转换中心合并完整 PDF 文件。', ['pdf'], multiple, 'flyingmouse'), explicitOnly: true },
  route('pdf/split', '拆分 PDF', '将 PDF 拆为多个文件。', ['pdf'], single),
  route('pdf/cut', '按页码切割 PDF', '选择要导出的页面。', ['pdf'], single),
  route('pdf/text', '提取 PDF 文本', '导出文档中的可选择文字。', ['pdf'], single),
  route('pdf/images', '提取 PDF 图片', '提取页面中的嵌入图片。', ['pdf'], single),
  route('pdf/security', 'PDF 安全副本', '设置水印、密码、遮盖文字或移除元数据。', ['pdf'], single),
  route('pdf/scan', '生成仿真扫描件', '生成具有扫描效果的副本。', ['pdf'], single),
  route('pdf/caj', '转换 CAJ 为 PDF', '在本机批量转换 CAJ 文档。', ['caj']),
  route('word/replace', 'Word 批量替换', '批量替换 DOCX 文档中的文字并生成新副本。', ['docx']),
  route('word/merge', '合并 Word', '按当前顺序合并 DOCX 文档。', ['docx'], multiple),
  route('word/split', '拆分 Word', '按页、段落或标题拆分文档。', ['docx'], single),
  route('word/cut', '切割 Word', '按范围导出文档节选。', ['docx'], single),
  route('excel/compare', 'Excel 两表核对', '默认按清单顺序替换主表和对照表，核对主键与字段差异。', WORKBOOKS, { ...multiple, maximumAssets: 2 }),
  route('excel/merge', '合并 Excel', '将多个 Excel 数据表合并为主表。', WORKBOOKS, multiple),
  route('excel/profile', 'Excel 数据质检', '检查缺失值、字段分布并导出质量报告。', WORKBOOKS, single),
  route('excel/process', '清洗 Excel', '去空格、去重、分组与排序，输出新文件。', WORKBOOKS, single),
  route('excel/split', '拆分 Excel', '按指定字段将工作簿拆为多个文件。', WORKBOOKS, single),
  route('excel/structure', '预览 Excel 结构', '检查工作表、字段和样本行。', WORKBOOKS, single),
  route('document/table', '表格 OCR', '从图片或 PDF 识别表格并校对后导出。', [...OCR_IMAGES, 'pdf'], single, 'ocr'),
  route('document/index', '建立文档索引', '加入本地全文检索索引。', ['pdf', 'docx', 'xlsx', 'xlsm', 'txt', 'md', 'markdown', 'csv', 'json', 'log']),
  route('conversion/universal', '转换格式', '由本地转换引擎分析可用目标格式。', CONVERSION_EXTENSIONS, undefined, 'flyingmouse'),
  route('video/compress', '压缩视频', '降低视频文件体积。', VIDEO_EXTENSIONS, single, 'ffmpeg'),
  route('video/cut', '截取视频', '截取视频中的指定时间段。', VIDEO_EXTENSIONS, single, 'ffmpeg'),
  route('video/audio', '提取音频', '导出视频的音轨。', VIDEO_EXTENSIONS, single, 'ffmpeg'),
  route('video/concat', '合并视频', '按队列顺序拼接视频片段。', VIDEO_EXTENSIONS, multiple, 'ffmpeg'),
  route('file/archive/extract', '查看并解压', '查看一份 ZIP 或 7Z 的文件清单，可勾选要解压的文件。', ['zip', '7z'], single),
  route('file/archive', '打包归档', '将文件统一打包为 ZIP 或 7Z。', null)
]

const ROUTE_BY_ID = new Map(RESULT_ROUTES.map((item) => [item.id, item]))
export const allowsMultipleFiles = (id) => ROUTE_BY_ID.get(id)?.capability?.maximumAssets !== 1
const extensionOfPath = (path) => {
  const filename = path.split(/[\\/]/).pop() || ''
  return filename.toLowerCase().match(/\.([^.]+)$/)?.[1] || ''
}
export function isManagedPath(path) {
  return typeof path === 'string' && /(^|[\\/])\.ppx_(recycle|history)([\\/]|$)/i.test(path)
}

export function userOutputs(assets, method = '') {
  if (!Array.isArray(assets) || method === 'file_batch_delete') return []
  return assets.filter((item) => !isManagedPath(typeof item === 'string' ? item : item?.path))
}

const reasonForInvalid = (asset) => {
  if (!asset || typeof asset !== 'object') return '结果项无效'
  if (isManagedPath(asset.path)) return '回收站和历史备份文件需要先恢复'
  if (asset.kind === 'directory') return '文件夹不能作为此处的结果文件'
  if (asset.exists === false) return '文件已移动或删除'
  if (typeof asset.path !== 'string' || !asset.path.trim()) return '缺少可用的文件路径'
  return ''
}

function prepareAssets(assets) {
  const seen = new Set()
  const files = []
  const skipped = []
  for (const asset of Array.isArray(assets) ? assets : []) {
    const invalid = reasonForInvalid(asset)
    const identity = invalid ? '' : fileIdentity(asset.path)
    if (invalid || seen.has(identity)) {
      skipped.push({ asset, reason: invalid || '与已选结果路径重复' })
      continue
    }
    seen.add(identity)
    files.push({ asset, extension: extensionOfPath(asset.path) })
  }
  return { files, skipped }
}

function routeForFormats(route, includes) {
  if (route.id === 'conversion/images-pdf' && route.extensions.some((ext) => includes(ext) && !IMAGE_EXTENSIONS.includes(ext))) {
    return { ...route, dependency: 'flyingmouse' }
  }
  if (route.id === 'conversion/universal') {
    const sources = route.extensions.filter(includes)
    if (includes('pdf')) {
      return { ...route, sources, dependency: undefined, description: 'PDF 可直接转为 Word、Excel 表格或逐页图片。其他格式按本机引擎能力转换。' }
    }
    const office = ['doc', 'docx', 'odt', 'rtf', 'xls', 'xlsx', 'xlsm', 'ods', 'ppt', 'pptx', 'odp'].some(includes)
    if (office) return { ...route, sources, alternativeDependency: 'libreoffice', description: '可用 LibreOffice 将办公文档导出为 PDF，其他目标取决于本机转换引擎。' }
    return { ...route, sources }
  }
  return route
}

function planFor(prepared, route) {
  const assets = []
  const skipped = [...prepared.skipped]
  const allowed = route.extensions && new Set(route.extensions)
  for (const { asset, extension } of prepared.files) {
    if (allowed && !allowed.has(extension)) {
      skipped.push({ asset, reason: extension ? '不支持 .' + extension + ' 文件' : '文件没有可识别的扩展名' })
    } else {
      assets.push(asset)
    }
  }
  const maximum = route.capability?.maximumAssets
  if (maximum && assets.length > maximum) {
    const reason = '此操作最多接收 ' + maximum + ' 个文件，请先缩小选择范围'
    for (const asset of assets) skipped.push({ asset, reason })
    assets.length = 0
  }
  if (route.id === 'conversion/images-pdf' || route.id === 'conversion/universal') {
    const extensions = new Set(assets.map((item) => extensionOfPath(item.path)))
    route = routeForFormats(route, (ext) => extensions.has(ext))
  }
  return { route, assets, skipped, acceptedCount: assets.length, skippedCount: skipped.length }
}

export function planResultHandoff(assets, routeId) {
  const target = ROUTE_BY_ID.get(routeId)
  if (target) return planFor(prepareAssets(assets), target)
  const skipped = (Array.isArray(assets) ? assets : []).map((asset) => ({ asset, reason: '未找到可用的接力操作' }))
  return { route: null, assets: [], skipped, acceptedCount: 0, skippedCount: skipped.length }
}

// Build a single extension histogram for the chooser. Resolve the ordered
// assets and detailed skip reasons only for the action the caller requests.
export function getResultRoutes(assets, { summariesOnly = false } = {}) {
  const prepared = prepareAssets(assets)
  if (!prepared.files.length) return []
  const counts = new Map()
  for (const { extension } of prepared.files) counts.set(extension, (counts.get(extension) || 0) + 1)
  const total = prepared.files.length + prepared.skipped.length
  const candidates = []
  for (let item of RESULT_ROUTES) {
    if (item.explicitOnly) continue
    const acceptedCount = item.extensions ? [...new Set(item.extensions)].reduce((number, extension) => number + (counts.get(extension) || 0), 0) : prepared.files.length
    if (acceptedCount < (item.capability?.minimumAssets || 1) || acceptedCount > (item.capability?.maximumAssets || Infinity)) continue
    item = routeForFormats(item, (ext) => counts.has(ext))
    candidates.push(summariesOnly ? { route: item, acceptedCount, skippedCount: total - acceptedCount } : planFor(prepared, item))
  }
  return candidates.sort((left, right) => right.acceptedCount - left.acceptedCount || (left.route.extensions?.length ?? Infinity) - (right.route.extensions?.length ?? Infinity))
}
