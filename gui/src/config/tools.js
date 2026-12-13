// 侧栏、首页、命令搜索和模块中心共用稳定的工具与功能标识。
import { markRaw } from 'vue'
import { Connection, Cpu, Document, Edit, Files, FolderOpened, HomeFilled, Monitor, PictureFilled, Refresh, Stamp, Tickets, VideoPlay } from '@element-plus/icons-vue'

const feature = (id, label, keywords = [], options = {}) => ({ id, label, keywords, ...options })

export const TOOLS = [
  {
    id: 'conversion',
    name: '转换中心',
    desc: '图片 / Office / PDF / 音视频互转',
    icon: markRaw(Refresh),
    group: 'office',
    hue: '#0c9c8f',
    locked: true,
    defaultEnabled: true,
    capability: 'flyingmouse',
    badge: '内置 FlyingMouse',
    points: ['图片、Office、PDF、音视频互转', '混合批量与目标格式记忆', '图片合成 PDF 与 PDF 合并'],
    features: [
      feature('universal', '通用格式转换', ['格式', '转换', 'Office', 'PDF 转 Word', 'Word 转 PDF', 'PDF 转图片', 'PDF 转 JPG', 'Excel 转 PDF', '文档转换', '表格转换', '视频转换', '音频转换', '图片格式转换', 'MP4 转 MP3', 'docx', 'xlsx', 'pptx', 'MP4', 'PNG', 'WebP', 'HEIC'], { featured: true }),
      feature('images-pdf', '图片合成 PDF', ['图片转 PDF', '照片转 PDF', 'JPG 转 PDF', 'PNG 转 PDF', '多图排版', '一页多图', '纸张', '装订'], { featured: true }),
      feature('merge-pdf', '整份 PDF 合并', ['整份合并', '批量组合 PDF', '整本合订']),
      feature('engine', '转换引擎与说明', ['FlyingMouse', '依赖', '运行时', '非商用'])
    ]
  },
  {
    id: 'image',
    name: '图片处理',
    desc: '压缩 · 水印 · 裁剪 · OCR',
    icon: markRaw(PictureFilled),
    group: 'office',
    hue: '#2b6fff',
    locked: true,
    defaultEnabled: true,
    points: ['批量压缩与水印', '裁剪、拼接与批量命名', '本地图片文字识别'],
    features: [
      feature('compress', '批量压缩图片', ['质量', '照片压缩', '调整尺寸', '目标大小', '压到指定 KB'], { featured: true }),
      feature('crop', '图片裁剪', ['尺寸', '比例', '证件照', '一寸', '二寸', 'DPI', '裁切']),
      feature('watermark', '批量添加水印', ['文字水印', '图片水印', '平铺', '透明度']),
      feature('rotate', '旋转与翻转', ['旋转', '镜像', '翻转']),
      feature('concat', '图片拼接', ['拼图', '长图', '网格', '横向', '纵向']),
      feature('rename', '图片批量命名', ['重命名', '序号', '预演']),
      feature('ocr', '图片 OCR 文字识别', ['图片转文字', '提取图片文字', '扫描', '识别文字', '校对'], { featured: true })
    ]
  },
  {
    id: 'pdf',
    name: 'PDF 工具',
    desc: '压缩 · 拆分 · OCR · 安全',
    icon: markRaw(Files),
    group: 'office',
    hue: '#e0533d',
    locked: true,
    defaultEnabled: true,
    points: ['扫描件 OCR', '合并、拆分与压缩', '页面编辑与安全副本'],
    features: [
      feature('compress', '压缩 PDF', ['减小体积', '文件瘦身', '图片重采样', '降低分辨率'], { featured: true }),
      feature('merge', '合并 PDF', ['PDF 合并', '组合 PDF', '按页合并', '指定页码', '书签', '加密文档合并'], { featured: true }),
      feature('pages', 'PDF 页面工作台', ['页面管理', '页面编辑', '缩略图', '重排', '调整顺序', '旋转', '删除页面', '页码'], { featured: true }),
      feature('ocr', '扫描 PDF OCR', ['双层 PDF', '可搜索 PDF', '扫描件文字识别', '提取扫描文字', '识别 PDF', '校对'], { featured: true }),
      feature('split', '拆分 PDF', ['按页拆分', '按书签拆分', '分割 PDF', '按大小拆分']),
      feature('cut', '按页码切割 PDF', ['提取页面', '页码范围', '抽取页', '导出指定页', '奇偶页']),
      feature('text', '提取 PDF 文本', ['PDF 转文本', 'PDF 转文字', '复制文字', 'Markdown', 'HTML', 'TXT']),
      feature('images', '提取 PDF 图片', ['导出内嵌图片', '提取原图', '内置图片']),
      feature('security', 'PDF 安全副本', ['水印', '脱敏', '密码', '加密', '移除元数据', '隐私']),
      feature('caj', 'CAJ 转 PDF', ['CAJ', '知网', '文献']),
      feature('scan', 'PDF 转仿真扫描件', ['扫描效果'])
    ]
  },
  {
    id: 'word',
    name: 'Word 工具',
    desc: '拆分 · 切割 · 合并 · 替换',
    icon: markRaw(Tickets),
    group: 'office',
    hue: '#2b579a',
    locked: true,
    defaultEnabled: true,
    capability: 'libreoffice',
    points: ['按页码或标题拆分', '按范围切割与多文档合并', '多文档批量查找替换'],
    features: [feature('split', '拆分 Word', ['页码', '段落', '标题', '按章节拆分', '分割文档', 'docx'], { featured: true }), feature('cut', '切割 Word', ['页码范围', '提取页面', 'docx']), feature('merge', '合并 Word', ['多文档', '拼接文档', '插入分页符', 'docx'], { featured: true }), feature('replace', 'Word 批量替换', ['查找替换', '页眉页脚', '表格', '批量改文字', '全文替换', 'docx'], { featured: true })]
  },
  {
    id: 'excel',
    name: 'Excel 工具',
    desc: '清洗 · 核对 · 拆分 · 合并',
    icon: markRaw(Document),
    group: 'office',
    hue: '#1f9d55',
    locked: true,
    defaultEnabled: true,
    points: ['数据结构预览与质检', '批量清洗与分组导出', '两表主键核对与多表合并'],
    features: [
      feature('structure', '预览 Excel 结构', ['字段', '工作表', '表头', '公式', 'xlsx']),
      feature('profile', 'Excel 数据质检', ['列画像', '缺失值', '唯一值', '空白率', '列分布', 'xlsx'], { featured: true }),
      feature('process', '清洗 Excel 数据', ['排序', '分组', '表格去重', '删除重复行', '多级排序', 'xlsx'], { featured: true }),
      feature('compare', 'Excel 两表核对', ['对账', '差异', '比对', '核对', '对比', '主键', 'xlsx'], { featured: true }),
      feature('split', '按列拆分 Excel', ['分组导出', '拆表', '拆工作表', 'xlsx']),
      feature('merge', '合并 Excel 表格', ['多表合并', '合并工作簿', '合并工作表', '字段对齐', 'xlsx'], { featured: true })
    ]
  },
  {
    id: 'document',
    name: '文档中心',
    desc: '本地搜索 · 表格 OCR',
    icon: markRaw(Document),
    group: 'office',
    hue: '#4f7cff',
    defaultEnabled: true,
    badge: '本地索引',
    points: ['PDF / Word / Excel 全文检索', '本地文档增量索引', '图片和 PDF 表格识别'],
    features: [feature('search', '本地文档全文搜索', ['搜索内容', '索引', '检索', '按正文查找', 'PDF', 'Word', 'Excel'], { featured: true }), feature('index', '文档索引', ['智能收件箱', '目录', '增量索引', '重建索引', '本地文档库']), feature('table', '表格 OCR', ['图片表格', 'PDF 表格', '图片转 Excel', '扫描件转 Excel', '表格识别', '校对'], { featured: true })]
  },
  {
    id: 'file',
    name: '文件批处理',
    desc: '搜索 · 整理 · 压缩',
    icon: markRaw(FolderOpened),
    group: 'files',
    hue: '#0c9c8f',
    locked: true,
    defaultEnabled: true,
    points: ['按条件搜索并说明完整性', '搜索结果继续处理', '保留相对目录的 ZIP / 7Z'],
    features: [
      feature('search', '搜索文件', ['名称', '类型', '大小', '通配符', '日期', '查找文件'], { featured: true }),
      feature('classify', '自动分类文件', ['整理', '移动']),
      feature('copy', '批量复制文件', ['复制']),
      feature('delete', '安全批量删除', ['回收站', '预演'], { danger: true }),
      feature('recycle', 'PPX 回收站', ['恢复', '撤销', '清理']),
      feature('rename', '批量重命名', ['正则', '序号', '批量改名', '扩展名', '撤销'], { featured: true }),
      feature('dedup', '重复文件审查', ['去重', 'SHA-256', '同名', '核对报告'], { featured: true }),
      feature('archive', '压缩与解压', ['ZIP', '7Z', '压缩包', '打包', '归档', '解压缩', '按需提取'], { featured: true })
    ]
  },
  {
    id: 'workflow',
    name: '自动化工作流',
    desc: '串联工具 · 定时执行 · 目录监听',
    icon: markRaw(Connection),
    group: 'automation',
    hue: '#8b5cf6',
    defaultEnabled: true,
    badge: '本机运行',
    points: ['七个常用处理模板', '扫描、核对报告与归档协作', '不完整扫描停止后续自动处理'],
    features: [feature('workflows', '编排工作流', ['自动化', '流水线', '批处理', '模板包', '预检', '检查配置', '复制步骤', '禁用步骤'], { featured: true }), feature('triggers', '自动触发器', ['自动化', '定时', '目录监听', '计划任务'], { featured: true }), feature('history', '运行记录', ['工作流历史', '日志', '步骤结果', '导出', '续跑', '沿用'])]
  },
  {
    id: 'webauto',
    name: '网页数据采集',
    desc: '点选字段 · 翻页 · 导出',
    icon: markRaw(Cpu),
    group: 'automation',
    hue: '#0a8f6b',
    defaultEnabled: true,
    capability: 'playwright',
    badge: '按需下载内核',
    points: ['可视化点选字段', '自动翻页与详情页', '本地筛选、去重与多格式导出'],
    features: [feature('collect', '采集网页数据', ['抓取', '爬取', '翻页', '网页导入', '采集历史', '去重', 'Excel', 'Word', 'CSV', 'JSON'], { featured: true })]
  },
  {
    id: 'text',
    name: '文本工具',
    desc: '格式化 · 差异比较 · 编码',
    icon: markRaw(Edit),
    group: 'more',
    hue: '#7c5cff',
    defaultEnabled: true,
    points: ['JSON 格式化与查询', '文本和列表差异比较', 'JWT 本地结构与时效诊断'],
    features: [
      feature('json', '格式化 JSON', ['校验', '查询', '压缩', '格式化代码', '路径查询'], { featured: true }),
      feature('transform', '转换文本', ['大小写', '全半角', '逐行转换']),
      feature('dedup', '文本去重与排序', ['重复行', '自然排序', '行频次', '次数统计']),
      feature('replace', '批量查找替换', ['正则', '替换', '文本替换']),
      feature('diff', '文本差异比较', ['Diff', '列表', '对比', '比较文本', '忽略空白', '只看变化'], { featured: true }),
      feature('jwt', 'JWT 本地诊断', ['Token', 'Payload', '过期', '有效时间'])
    ]
  },
  {
    id: 'video',
    name: '视频处理',
    desc: '压缩 · 截取 · 合并',
    icon: markRaw(VideoPlay),
    group: 'more',
    hue: '#d6447a',
    defaultEnabled: false,
    capability: 'ffmpeg',
    badge: '需要 FFmpeg',
    points: ['压缩与截取', '提取音频', '多段视频合并'],
    features: [feature('compress', '压缩视频', ['码率', '目标大小', '视频瘦身', '静音']), feature('cut', '截取视频片段', ['时间轴', '裁剪视频', '剪辑']), feature('audio', '提取视频音频', ['视频转音频', 'MP3', 'AAC', '音轨', '采样率']), feature('concat', '合并视频', ['拼接', '视频合成'])]
  },
  {
    id: 'seal',
    name: '印章图片生成',
    desc: '圆形 / 椭圆印章 · PNG 导出',
    icon: markRaw(Stamp),
    group: 'more',
    hue: '#d6342f',
    defaultEnabled: false,
    badge: '不含数字签名',
    points: ['圆形或椭圆图形', '自定义文字与弧度', '透明 PNG'],
    features: [feature('design', '生成印章图片', ['圆章', '椭圆章', 'PNG'])]
  },
  {
    id: 'maintenance',
    name: '设置与维护',
    desc: '健康检查 · 备份恢复',
    icon: markRaw(Monitor),
    group: 'advanced',
    hue: '#536dfe',
    defaultEnabled: true,
    badge: '跨平台',
    points: ['核心环境与可选能力检查', '完整本地备份与安全恢复', '隐私安全的诊断报告'],
    features: [feature('health', '应用健康检查', ['诊断', '依赖', '环境', '检查能力'], { featured: true }), feature('backup', '备份与恢复', ['迁移', '数据', '设置', '还原', '偏好', '取消恢复'], { featured: true }), feature('diagnostics', '生成诊断报告', ['日志', '支持', '反馈', '预览报告'])]
  }
]

export const GROUPS = [
  { id: 'office', label: '文档与数据' },
  { id: 'files', label: '文件' },
  { id: 'automation', label: '自动化' },
  { id: 'more', label: '更多工具' },
  { id: 'advanced', label: '高级工具' }
]

export const HOME = { id: 'home', name: '首页', icon: markRaw(HomeFilled) }

export const toolById = (id) => TOOLS.find((tool) => tool.id === id)
export const featureById = (toolId, featureId) => toolById(toolId)?.features?.find((item) => item.id === featureId)

// 首屏先按办公常见任务分布，再由用户自己的收藏置顶。
export const HOME_ACTION_ORDER = ['conversion:universal', 'pdf:merge', 'word:replace', 'excel:compare', 'image:compress', 'document:table', 'file:rename', 'workflow:workflows']
