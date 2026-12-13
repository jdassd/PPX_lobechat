# Word 与 Excel 工具对标

以本轮改动前的 `916e141` 为基线。比对范围是工具箱已有的文档批处理和表格数据处理入口。竞品能力来自官方帮助，本项目的实现和限制来自源代码与差异检查，未启动桌面程序或执行测试。

## Word

| 已有流程与参考 | 改动前的差距 | 本轮实现 | 仍有差距 |
| --- | --- | --- | --- |
| [WPS 多文件替换](https://www.wps.cn/learning/question/detail/id/333844)、[Word 查找与替换](https://support.microsoft.com/zh-cn/word/training/find-and-replace-text-in-word) | 多条规则直接执行，难以提前看出替换范围和顺序影响。跨格式的词可能漏掉或使整段格式改变。 | 可调整规则顺序，按大小写、全字、正文、表格、页眉页脚控制范围。预览列出每条规则和每份文件的命中数、读取失败、替换前后片段，可一键移除未命中文档。跨相邻格式片段的替换沿用首字样式，保留命中范围外的格式。 | 限同一段落内的字面匹配。跳过域、超链接、文本框、受保护控件和修订中的文字。未做通配符、按格式替换或逐处确认。 |
| [WPS 按页、节或标题拆分](https://www.wps.cn/article/ban-gong-xiao-lv-word-ji-qiao-2026-n0w8rfB9.html) | 拆分前缺少文件清单，章节编号难辨。独立分页符、段首或段尾分页符可能造成空白或切错位置。 | 按页、内容块、分页符或标题预览文件名、范围和首段。支持 1–9 级标题、段落直接大纲级别，可按章节名或前缀命名。分页符、分节符和段前分页按段落边界处理，表头重复标志和节的页眉页脚继承随内容保留。 | 每次最多 500 份。段落中间夹有分页符且两端都有正文时，需先整理分页位置。复合控件按完整内容块处理，不展开控件内标题。 |
| [WPS 分段取出指定内容](https://www.wps.cn/article/ban-gong-ji-qiao-wen-dang-chu-li-2026-e4oEjCdb.html) | 自定义页码容错可能忽略错项，导出前难核对总页数和选中范围。 | 自定义范围按原文顺序去重，支持中文分隔符和反向区间，越界或语法错误明确提示。可先检查保留页数与内容块数，跨边界的段落或表格行给出具体位置。结构与排版预览隔离过期响应。 | 按页操作需要本机 LibreOffice。排版受字体与渲染器影响，跨页内容块不能部分截断。抽取的 DOCX 会重新排版。 |
| [WPS 合并文档](https://www.wps.cn/article/ban-gong-ji-qiao-wen-dang-bian-ji-2026-GvmfiYaa.html)、[Word 插入文档](https://support.microsoft.com/zh-cn/word/insert-a-document-in-word) | 文件顺序与输出继承关系不清晰，合并前不便检查选中的来源。 | 可逐份预览，按需检查整个队列。逐节对比纸张、方向、页边距、页眉页脚和页码设置，可只查看差异与提示。已检查的队列在合并前和发布前复核输入状态。 | 合并沿用 [docxcompose 的首份文档规则](https://pypi.org/project/docxcompose/1.4.0/)，后续文档的独立页眉页脚不会随正文合并。未提供交互式分节编辑。 |

替换预览与导出调用同一套匹配器，每条规则只扫描一次自己的输入，下一条规则可以匹配上一条生成的文字。全字匹配以 Unicode 字母、数字和下划线为边界，连续汉字中查找子串时应关闭。页眉页脚内的表格需同时启用表格及页眉页脚。预览统计遍历所选文件，片段每份最多 5 处、总计最多 100 处。执行时重新读取文档，未命中但仍在队列里的文件会生成原样副本。

工作流允许保留两项都未填写的规则行，须至少填写一条查找内容。查找框中的空格会按字面匹配。只填查找内容会删除匹配文字，只填替换内容会提示补全查找条件。

Word 拆分和切割会核对当前预览对应的源文件。批量替换按文件保留检查结果，移除未命中文档后继续核验其余原件。大小或修改时间有变化时，该文件会提示重新预览，批次中的其他文件仍可处理。结构和排版预览翻页时也会检查原件。未预览时仍可直接执行，旧工作流无需补充签名。

Word 拆分按原分组编号记录输出。重试时核对源文件、各组实际内容块与文件名，以及已生成文件的大小和修改时间。工作流会把保留的文件和新生成的文件按原顺序合并。原件或输出发生变化、分页计划有差异、缺少可靠清单或中断时未保存完整结果，会提示核对预览和输出目录，按剩余页码切割或将未完成的章节单独拆分。大小和修改时间均未变化的内容替换可能无法识别。

拆分与切割还会检查 [Word 纵向合并单元格](https://learn.microsoft.com/en-us/dotnet/api/documentformat.openxml.wordprocessing.verticalmerge?view=openxml-3.0.1)的起始行。根据 [DOCX 表格合并结构](https://python-docx.readthedocs.io/en/latest/dev/analysis/features/table/cell-merge.html)跟踪同一列范围内的起始格与续行。若切口落在空白续行，明确有文字的首格又未选中、也无法由重复表头补回，会在导出前指出表格、行号和需一起保留的页码或内容块范围。遇到无法确认的合并关系则提示核对，不改写单元格内容。该检查不推断图表、域或嵌套表格的实际排版。

### 合并前的版式检查

WPS 建议按文件顺序合并后核对样式与页眉页脚。PPX 在合并前提供“检查版式”，以第一份文档末节为比较基准。后续文档的末节设置通常沿用主模板，正文中保留的分节仍可能影响前后内容。首份文件读取失败时，其他文档只列出设置，不会自动选择其他模板。各份文档默认展示末节，展开可查看其他节。

- [Word 的分节设置](https://python-docx.readthedocs.io/en/latest/dev/analysis/features/sections.html)把末节属性放在正文末尾，其他节属性放在对应的段落中。检查按此结构读取，提示修订或控件中的嵌套分节。尺寸以毫米显示，标准纸张按尺寸近似匹配。页边距中的短横线表示原件未明确设置。
- [页眉和页脚分别继承](https://support.microsoft.com/zh-cn/word/configure-headers-and-footers-for-different-sections-of-a-word-document)。检查区分常规页、首页和奇偶页，比较生效的 XML 定义及距页边的距离。页眉页脚原文和用于比较的摘要不返回前端。不会解码图片或比较整套样式与主题，标记的差异可能不影响外观，相同定义也可能引用不同图片。
- [Word 页码设置](https://support.microsoft.com/zh-cn/word/customize-page-numbers-and-their-formats-in-different-word-document-sections)显示编号起点与格式。起始值、页码域及旧文档中缓存的页数均不代表实际页数。文档间分页只插入分页符，不会创建独立分节或重置页码。需要核对排版时可在单份预览中启用 LibreOffice。
- 检查只读 DOCX 中的相关 XML，正文按段落流式处理。单份正文 XML 超过 64 MiB、单个版式部件超过 4 MiB 或版式部件合计超过 16 MiB 时单独提示。连续相同的分节设置合并展示，超过 60 组时显示前 59 组和末组，差异统计仍覆盖全部常规节。
- 检查可跳过，也可手动清除。检查时记录顺序、路径、大小及修改时间。检查后调整文件队列会使原结果失效，源文件大小或修改时间变化时停止发布。无法识别大小和修改时间均未改变的内容替换。旧工作流无需提供检查参数。

### 本机排版与缺页检查

Word 分页与转换中心的本地命令行共用 LibreOffice 路径查找，保留显式设置的 `FLYINGMOUSE_LIBREOFFICE_PATH` 和引擎自带的便携版。Windows 优先选择 [LibreOffice 命令行启动器](https://help.libreoffice.org/latest/zh-CN/text/shared/guide/start_parameters.html) `soffice.com`，也会检查 PATH、Program Files 和用户安装目录。macOS 支持系统和用户的 Applications 目录。找到程序后还会检查本机 Writer、Calc 和 Impress 组件。独立安装版 FlyingMouse 自行管理其引擎，详见[转换中心说明](conversion.md#实现约束)。

[随附转换引擎的处理说明](../../vendor/flyingmouse-format/office-convert.js#L20-L30)记录了一个排版风险。部分 WPS 文档包含公式和交叉引用时，LibreOffice 可能只导出前几页，仍报告成功。Word 的排版预览、页数计算、按页拆分和切割与转换中心的本机 PDF 导出共用[文档检查](../../api/core/office_ooxml.py)和[排版流程](../../api/core/office_pdf.py)。

- 检出 WPS 专有标记，或正文中公式和域标记分别达到 5 处时，先用 LibreOffice 在独立临时目录中另存 DOCX，再从该副本排版。普通 Word 文档也会声明 `wps` 形状命名空间，只有这种声明时，需同时出现公式和域才触发另存。
- DOCX 包根目录中的关系文件限 4 MiB。若无法确定正文位置，或临时副本打不开、缺少正文结构、原有正文文字全部消失，会停止排版并提示另存原件的副本。临时 DOCX 只用于确定版式，不替换源文件，也不作为拆分或切割的输出。
- 该处理可降低缺页风险，无法证明逐页内容完全一致。请先对照原件的最后一页和末段文字，再核对公式、交叉引用和选页边界。版式有差异时，可在 WPS 或 Word 中导出 PDF，再用 PDF 工具选页。

## Excel

| 已有流程与参考 | 改动前的差距 | 本轮实现 | 仍有差距 |
| --- | --- | --- | --- |
| [Power Query 预览与转换](https://learn.microsoft.com/zh-cn/power-query/power-query-ui) | 自定义字段与工作表原始列难区分，变更字段后可能继续使用旧的样本和选项。 | 显示原始列数与输出列数的差异，可恢复原表头。变更表头行、文件或字段后使旧结果失效，结构确认后可直接进入清洗。仅读表头的流程不再扫描数据行。 | 字段按原表位置改名。减少字段数会省略尾部列，界面明确提示。未实现完整查询步骤编辑器。 |
| [Power Query 列质量与分布](https://learn.microsoft.com/zh-cn/power-query/data-profiling-tools) | 不同值与仅出现一次的值含义易混淆，错误单元格与异常位置不够明确。 | 按选中列或整表统计有效、空白、错误、首尾空白、不同值与仅出现一次的值。可设置空值比例阈值、只看问题字段，追溯每类问题前 5 个原单元格。报告包含概览、字段画像、问题及处理建议。 | 不同值按去除首尾空白后的文本统计。数据类型由数值占比推断，未做业务规则校验。 |
| [Excel 多级排序](https://support.microsoft.com/zh-cn/excel/sort-data-in-a-range-or-table-in-excel)、[删除重复值](https://support.microsoft.com/zh-cn/excel/get-started/filter-for-unique-values-or-remove-duplicate-values)、[Power Query 重复项](https://learn.microsoft.com/zh-cn/power-query/working-with-duplicates) | 单列排序和固定保留方式难以处理同号多笔记录，样本去重后难追溯原行。 | 清洗和分表合并均可从实际输出列选择多级排序，按列设置方向，移动或移除级别，空值始终排末尾。去重按原始顺序保留首行或末行，可忽略大小写、保留键含空值的记录。清洗样本显示原行号和重复项的保留位置，分组可导出工作簿和 JSON。 | 清洗样本默认查看主表表头之后的前 30 行，不含附加分表。执行才对全部行处理。未支持按颜色、图标或自定义序列排序。 |
| [WPS 智能表格按列拆分](https://help.wps.cn/c/airsheet-gzb/2084907845446557697)、[Excel 工作表命名规则](https://support.microsoft.com/zh-cn/excel/rename-a-worksheet) | 原来只输出多个工作簿，分组限制造成的遗漏难以提前判断。 | 可以分为多个文件，或写进一个工作簿的多张表。预览显示分组数、文件数、输出与跳过行数、命名和跳过原因，各列出前 100 组。处理工作表禁用字符、31 字长度和重名。 | 依据单列分组，按组内行数从多到少应用上限。未提供云端协作、联动更新或按成员分发。 |
| [Power Query 追加查询](https://learn.microsoft.com/zh-cn/power-query/append-queries) | 首表限定输出字段，后续分表独有字段易被遗漏，同一文件多张工作表要分开处理。 | 可按首表映射异名字段，或按首次出现的列名顺序保留全部列并为缺失值补空。可从同一工作簿追加一张或其余全部可见表，分别设置表头行和工作表。预览显示输入、去重、输出行数和排序后的前 30 行。 | 全部列模式按原列名匹配，不同时应用手工映射。公式涉及列重排时需改用缓存值。未接入外部数据库或自动刷新。 |
| [Excel 电子表格比较](https://support.microsoft.com/zh-cn/excel/basic-tasks-in-spreadsheet-compare)、[Power Query 多列匹配](https://learn.microsoft.com/zh-cn/power-query/merge-queries-overview) | 字段名不一致时核对困难，重复主键会掩盖记录。直接导出不便先判断匹配质量。 | 可指定两张表各自的表头，按单键或组合键匹配，支持异名字段对应、去除首尾空白、忽略大小写及非主键数值的绝对容差。预览扫描两表，导出分为概览、差异、两张单侧记录表、待核对和字段对应，列出源行号。 | 核对所选数据字段，未做 VBA、图表、格式、名称管理器或工作簿结构的逐项比较。无模糊匹配。 |

### 数据口径与兼容

- Excel 多工作簿拆分、分组清洗导出可能先产生部分文件。已有输出却无法将每一项与未完成的分组准确对应时，不会自动整批重做。请核对已生成的分组、汇总表和 JSON，可只选缺少的导出项，或将未完成的分组另存为工作簿后再处理。
- 清洗先按选项去除空白，再去重、排序、分组。数字和文本分开判断。质检中的重复计数按单列计算，不能直接视为多字段去重预计删除的行数。
- 结构定义中间的空字段沿用原位置的列名。只改分隔符时同步更新已确认的结构，未确认的手工编辑保持原样。读取时按 [openpyxl 的工作表范围说明](https://openpyxl.readthedocs.io/en/stable/optimized.html#worksheet-dimensions)重置只读流的边界，避免第三方软件低估行数导致漏读。数据超出表头所覆盖的列时提示先补齐表头。
- 参照 [Excel 保留前导零和大数](https://support.microsoft.com/zh-cn/excel/keeping-leading-zeros-and-large-numbers)，结构、清洗与合并样本及核对报告都显示整数纯零占位格式的前导零，如 `00000`。排序、分组、去重和核对使用原值，数值 1 与文本“00001”不同。未模拟带分段、颜色、分隔符的完整数字格式。长编号应在源表存为文本，已被源软件舍去的数字无法复原。
- 核对公式文本时，真公式与外观相同的文字分开匹配。Excel 错误值与同名文本也会区分，差异明细附两侧类型。合并预览与导出共用 [A1 公式平移](https://openpyxl.readthedocs.io/en/stable/formula.html#translating-formulae-from-one-location-to-another)，清洗样本按样本输出顺序估算公式行号，同时输出主表和分组时以主表为准。
- 按 [Excel 规范与限制](https://support.microsoft.com/zh-cn/excel/excel-specifications-and-limits)检查表头、组合主键、报告和数据单元格。文本过长、换行超限或含不可写入字符时会提示。数据工作簿中若原整数经写入库转换后会改变，提示原工作表与单元格，避免静默舍入。核对报告以文字记录原值。
- 可先套用预设再选文件。工作表或表头行变化时重读列名，预设中失效的主键、比对列、字段对应、分组、去重、排序、拆分与质检字段会保留并提示修正。两表核对需明确主键，若没有已对应的非主键列，还需确认只检查主键是否存在。
- 新建两表核对工作流时，默认比较字段内容，须填写主键。比对字段留空会比较全部已对应的非主键列。若两表只有主键同名，须先补充异名列的对应关系，或选择“仅核对主键是否存在”。旧流程未指定核对方式时沿用原规则，主键留空会选取首个匹配列。
- 工作流合并表格及清洗附加分表时，每张表默认沿用步骤的表头行。可为单表另设行号，恢复默认后重新跟随步骤设置。已保存的逐表行号继续优先。工作表名称留空时读取活动工作表，活动页不含单元格时回退到第一张数据工作表。
- 主键不完整、含错误值的记录，以及任一侧主键重复所涉及的两侧记录，都进入待核对，不混入一致、差异或单侧记录。核对预览各展示前 100 个差异和待核对项，单侧各展示前 30 行、前 100 列，较长内容截短展示。导出按完整结果写入。
- 仅读取 `.xlsx`、`.xlsm`、`.xltx`、`.xltm`。清洗、合并和拆分另存为数据工作簿，保留支持的数值格式，未复制原表宏、图形和整套版式。保留公式时，输出前检查本行相对引用及列位置，拒绝无法安全平移的引用。选择缓存值时使用源文件上次计算保存的结果，缺少缓存会提示重新计算。报告将公式样式的源文本保存为文本。
- 表头行以上的标题和整行空白不计入数据。结构预览的总行数来自工作表范围估计，可能包含空白行。核对、拆分及合并的预览均重新读取完整数据，导出时再读一次。界面任务会核验工作表名、表头行号及列名顺序，如有变化则提示重读。仅数据行变化时，以执行时的数据为准。旧工作流可继续省略表头校验信息。全量处理仍受本机内存约束。

### 代码入口

- Word 的分段与页码计划位于 `api/word.py`，纵向合并检查位于 `api/core/word_table_ranges.py`，合并前版式检查位于 `api/core/word_merge.py`，规则匹配和局部文本写回位于 `api/core/word_replacement.py`，LibreOffice 路径发现位于 `api/core/office_runtime.py`。界面位于 `gui/src/components/word/` 和 `gui/src/components/shared/WordPreview.vue`。
- Excel 的表格读取与变换位于 `api/excel.py`，核对、质检和导出校验分别位于 `api/core/excel_compare.py`、`api/core/excel_profile.py`、`api/core/excel_cells.py`。表头与核对参数的预检和执行共用 `api/core/excel_options.py`。界面位于 `gui/src/components/excel/` 和 `gui/src/components/shared/OperationForm.vue`。
