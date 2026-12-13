# PDF 工具对标记录

对比基线为 `pc_tools3` 分支的 `916e141`。页面组织、压缩和文档保护主要参考 Adobe Acrobat 桌面版，中文选页习惯参考 WPS PDF。CAJ 和仿真扫描分别参考有对应功能的产品。下表覆盖 PDF 工具原有的 11 个入口，提取文本与提取图片合并说明，并另列转换中心的 PDF 转 Word。另见[整页转图片](pdf-images.md)和[转 Excel](pdf-excel.md)。本轮仅依据官方资料与代码静态核对，未操作桌面界面，未运行测试，未在实机验证转换效果、速度和内存占用。

| 现有功能 | 竞品与参考操作 | 原有差距 | 本轮改动及边界 |
| --- | --- | --- | --- |
| 压缩 PDF | [Acrobat PDF 优化器](https://helpx.adobe.com/sg/acrobat/desktop/create-documents/optimize-pdfs/pdf-optimizer-settings.html)可独立控制图像压缩，并按体积收益决定是否替换 | 低、中、高和自定义 DPI 全部把页面转为图片，文字和链接丢失，也没有前后体积对照 | 新界面默认保留文字，清理冗余对象并压缩数据流。可单独勾选大图有损重压，显示源文件与副本大小。保留文字模式未变小时输出原内容的等大副本。旧整页图像模式仍可选，并明确文字层与原加密设置会丢失 |
| 合并 PDF | [Acrobat 合并设置](https://helpx.adobe.com/acrobat/desktop/edit-documents/combine-files/combine-files.html)提供合并书签选项 | 已能调整文件顺序并分别填页码及密码，但非法页码会被略过，整份文件可能漏掉 | 可先检查每份文件的页数和合并后的起止位置，再选择用文件名生成一级书签。任一文件的选页有误都会指出文件并停止。暂不重建每份原文档的多级书签树 |
| 拆分 PDF | [Acrobat 拆分](https://helpx.adobe.com/uk/acrobat/desktop/edit-documents/organize-pages/split-pdfs.html)支持页数、大小和一级书签，[WPS PDF 拆分](https://www.wps.cn/article/ban-gong-xiao-lv-xiao-lv-gong-ju-2026-32ui3fOl.html)支持分割点 | 只能按固定页数拆分，界面限制每份 50 页 | 增加按文件大小、一级书签和分割点拆分。可指定文件名前缀并预览各组页码。按大小拆分不会进一步压缩页面，单页已超限时会说明对应页码 |
| 页码切割 | [WPS 提取页面](https://vip.wps.cn/privilege_page/privilege_detail?id=pdf_extpage)提供奇偶页、横纵向筛选和按页另存 | 只有区间和手写列表，需要手动分组才能逐页另存 | 可按奇偶页或方向选页，合为一份、每页一份或按自定义分组导出。拆分与切割可显式带入同一份输入，切换后需重新填写密码 |
| 页面工作台 | [WPS 缩略图提取与重排](https://www.wps.cn/article/pdf-page-extract-tool-guide.html)、[Acrobat 页码](https://helpx.adobe.com/ie/acrobat/desktop/edit-documents/use-headers-and-footers/add-numbers.html) | 多选后可移动、旋转、删除，提取选中页需另填范围。旋转页的编号位置不可靠 | 缩略图支持 Shift 连选、奇偶页、方向、反选、倒序、向左或向右旋转。可直接按当前顺序导出所选页或逐页另存。支持跳过封面、字号和页码总数。未加入跨文档插入、替换或复制页面 |
| 提取文本及图片 | [Acrobat 导出文本和内嵌图片](https://helpx.adobe.com/au/acrobat/using/exporting-pdfs-file-formats.html)区分整页转图与图片提取，支持排除小图 | 默认只读第一页，自定义页码无效时可能回退为全文。Markdown、HTML 也保存为 TXT。按资源表提图会混入未绘制的共享资源，并遗漏行内图片，结果只返回前 50 个路径 | 新界面默认全部页，可选区间、自定义、奇偶页。纯文本、Markdown、HTML 使用相应扩展名。文本预览最多 12,000 字符，保存时写入完整内容。按选页实际绘制的位置提取原始位图，支持行内图片、最小像素过滤、跨页去重和完整结果分页。未提供相似图识别或矢量图形提取 |
| 安全副本 | [Acrobat 查找并遮盖](https://helpx.adobe.com/acrobat/desktop/protect-documents/redact-pdfs/redact-text.html)、[图片遮盖](https://helpx.adobe.com/acrobat/desktop/protect-documents/redact-pdfs/redact-images.html)、[隐藏信息处理范围](https://helpx.adobe.com/ie/acrobat/desktop/protect-documents/redact-pdfs/redacting-sanitizing.html)、[打开与权限密码](https://helpx.adobe.com/acrobat/desktop/protect-documents/protect-with-passwords/security-options.html)及[水印](https://helpx.adobe.com/uk/acrobat/desktop/edit-documents/add-backgrounds-and-watermarks/add-watermarks.html) | 需要手填矩形坐标，未命中指定文字也可能生成副本。清理文档信息时未移除根目录 XMP，水印放不下时可能无提示 | 可在原页预览中框选图片或文字，按行查找多个词，逐项查看命中页数、区域数和第一处原页。已有遮盖标记冲突、处理后仍可检索到目标文字或水印放不下时停止生成。支持清理标准文档信息和文档级 XMP。尚无模式搜索、逐项勾选文字命中、完整隐藏信息清理 |
| PDF 转 Word | [WPS PDF 转 Word](https://help.wps.com/c/wps-pdf-conversion/2080534255330676738-guide-to-using-pdf-to-word-feature-in-wps-pdf?entry=category)支持批量选页、标准转换和扫描件识别，增强模式可识别图片、表格和公式。[多页 PDF 作为图片插入 Word](https://www.wps.com/office-quick-solution/pdf-troubleshooting/insert-a-multi-page-pdf-into-microsoft-word-as-images/)可保留页面外观 | 旧任务手工拼接 DOCX，可能覆盖同名文件。转换中心依赖外部引擎，缺少逐文件选页、本地可编辑表格和整页图片选项 | 可逐份选页，保留原引擎，增加本机可编辑文档、扫描页 OCR 和整页图片三种方式。普通带框表格及边界明确的矩形合并单元格可编辑，复杂页可保留整页图并列明原页码。多栏、公式和图文混排仍可能需要手动调整 |
| 扫描件 OCR | [Acrobat 扫描识别](https://helpx.adobe.com/acrobat/desktop/create-documents/scan-documents-to-pdfs/recognize-text.html)支持选择页码、识别语言及生成可搜索 PDF | PPX 已有本地识别、页码范围、方向处理和可搜索 PDF 输出 | [扫描 PDF OCR](documents.md)可按行校对识别结果。转 Word 时另有本机识别方式，低置信度文字标黄，识别失败的页面保留原图。文字查找要求原件有可搜索的文字层，图像中的字可在安全副本中手动框选 |
| CAJ 转 PDF | [迅捷 CAJ 转 PDF](https://app.xunjiepdf.com/caj2pdf/)支持批量转换 | PPX 已按文件记录成功和失败，混合任务在面板里需手动剔除成功输入 | 增加“仅保留失败输入”，只按记录中的真实源文件匹配，保留已生成的文件。仍限内嵌可恢复 PDF 的 CAJ，未增加 HN、C8 和加密载荷支持 |
| 仿真扫描 | [Look Scanned](https://zh.lookscanned.io/zh-CN)支持模拟纸张效果并输出扫描件 PDF | 原功能仅导出逐页图片，噪点数值为零会被替换成默认强度 | 可直接生成一份多页图像 PDF，也可继续逐页导出图片。噪点支持真正归零。此操作只改变视觉效果，不进行 OCR |

## 页码与输出约定

- 输入页码使用原文档中从 1 开始的物理页序。切割、合并和提取接受中英文逗号、分号和换行，按照输入顺序去重。兼容旧区间写法，`5-3` 仍按 `3-5` 理解。按组导出时分号或换行分组，各组内部独立去重。
- 合并、页码切割、提取文本和提取图片可看缩略图选页。页码切割的“每组一份”仍用文字输入，以保留组间分隔符和跨组重复页。文本可在勾选保存后单独预览，预览不产生文件。选择缩略图或检查计划后，即便更改了输出目录，生成时仍核对同一源文件的版本。
- PDF 的[打开密码和复制权限](https://pymupdf.readthedocs.io/en/latest/classes/document/security.html)分别判断。缩略图和页码计划只要求能打开文档。预览可复制的原文、提取文字或图片、逐页转图、仿真扫描及通用转换中的 PDF 内容导出都要核对复制权限。禁止复制时，可在源文件的密码栏填写所有者密码。仅设所有者密码且允许复制的 PDF 不要求输入密码，打开密码与所有者密码相同时也能识别所有者身份。
- 通用转换将 PDF 原件直接打包为 ZIP 时保留原保护设置。PDF 转图片得到的 ZIP 包含新生成的图片，需要复制权限，图片和 ZIP 不继承密码。涉及选页或解密的外部引擎转换仅接收经过授权的临时输入，不向命令行传入 PDF 密码。项目固定的 [PyMuPDF 1.24.9 使用 MuPDF 1.24.8](https://pymupdf.readthedocs.io/en/latest/changes.html#changes-in-version-1-24-9)。该版本[检查是否需要密码时会尝试空密码](https://github.com/ArtifexSoftware/mupdf/blob/1.24.8/source/pdf/pdf-crypt.c#L763-L770)，因此在授权前检查一次，生成图片压缩包时通过文档元数据判断是否提示密码保护已移除。
- 页面工作台按当前排列顺序输出。奇偶页按原页序匹配，方向选择包含已进行的旋转，正方形按纵向处理。撤销和重做同时恢复选区与所在分页。只为当前屏幕请求缩略图，最多缓存四屏，选择方向时才读取整份文档的页面方向。
- 分割点表示在指定页之后断开。如 `3,9` 将 12 页文件拆成 1–3、4–9 和 10–12 页。按一级书签拆分时，指向同页的书签共用一个分割位置，首个有效书签之前的内容单独保存。
- PDF 拆分、多文件切割和页面工作台逐页另存会按原排列位置记录每份文件。部分导出后正常取消或报错，任务中心与工作流先核对原文件、分组、名称和已生成文件的大小及修改时间，再按原编号补齐未完成项。工作流合并新旧结果后按原序交给后续步骤，普通重试的记录只列出本次处理项。页面工作台的默认时间前缀也会沿用首次生成的名称。
- 逐页导出图片及仿真扫描的“逐页图片”会在成功记录里保留对应 PDF 的大小和修改时间。重试时按原页码补齐缺页。若原文件改变，或已导出部分图片但历史缺少可核对的版本和页码，需先核对已有结果再重新选择。失败明细和已生成文件分别分页，全部失败时也能查看具体原因。
- 如果应用异常退出、旧记录缺少分组或已生成文件发生变化，不会猜测哪些文件已经完成。请按提示核对已记录的数量和实际文件，再在按页码切割或页面工作台中选择剩余页面。PDF 提图按页面和图片位置筛选、去重，部分生成后无法可靠还原全部位置，需核对输出目录再选剩余页码。
- 按大小拆分时 1 MB 取 1,000,000 字节。先成倍扩大候选页数，再用二分法核算分界。通过写入计数器获取每个候选 PDF 的序列化大小，不在磁盘保存候选文件。正式输出前会再检查实际字节数。与按页数拆分相比，按大小拆分需要额外读取和编码。
- 合并、拆分、切割及检查计划使用可定位的文件流，避免 [PyPDF2 按文件名读取时复制整份原文](https://pypdf2.readthedocs.io/en/3.0.0/_modules/PyPDF2/_reader.html)。合并时保留输入流直至[写出阶段的间接引用处理](https://pypdf2.readthedocs.io/en/3.0.0/_modules/PyPDF2/_writer.html)结束，发布前再次核对所有输入。页树和被引用资源仍可能占用较多内存。
- 整页图像压缩和仿真扫描 PDF 使用 [PyMuPDF 的增量保存](https://pymupdf.readthedocs.io/en/latest/document.html#Document.save)。每处理 24 页或当前批次估算达到 32 MiB 时，将结果写入同一临时 PDF 并重新打开，全部完成再发布。该阈值用于分批，单页渲染、图像处理和引擎缓存另需内存。
- 检查计划不写文件、不开新任务，最多展示前 100 行，统计涵盖全部分组。检查与生成复用同一套选页规则。修改输入或设置会清空旧计划，已检查文件的大小或修改时间发生变化时要求重新核对。该检查无法识别保留大小和修改时间的内容替换。
- 图片提取依据 [PyMuPDF 的页面绘制信息](https://pymupdf.readthedocs.io/en/latest/classes/page/images.html)和[页面图像块](https://pymupdf.readthedocs.io/en/latest/textpage.html)。排除未绘制的共享资源及完全在裁切框外的位图，按绘制位置逐次导出。勾选去重时，引用图片按对象与蒙版识别，行内图片按尺寸、像素摘要和可用蒙版识别。同一底图匹配到不同的透明蒙版时，记录失败并继续其他图片。按原始像素提取可能保留被裁切或遮挡的区域，无法还原图层叠加后的页面外观。
- 提图时先读取位图尺寸，再按需获取[像素摘要](https://raw.githubusercontent.com/pymupdf/PyMuPDF/1.24.9/src/__init__.py#L11621-L11664)。引擎在获取摘要时会解码同页所有位图。如果待提取页含单张超过 4,800 万像素或尺寸异常的位图，跳过该页并列明原因，其余页继续处理。此时可尝试在转换中心降低 DPI 后整页转图。
- 输出按单个文件原子写入，遇到同名项会增加序号。自动生成的名称为页码、分组序号和扩展名留出空间。取消或磁盘故障前已经完成的文件保留。合并、拆分、页码切割、页面工作台和仿真扫描生成的副本不继承源文件的密码。如需加密使用安全副本重新设置。
- 十个面板均支持从当前任务的实际输出继续处理。修改参数后不再沿用上一批结果，文字提取仅在导出文件后显示继续处理入口，CAJ 只列出本次任务生成的文件。失败或取消时仍可逐项检查已经生成的文件。
- 同一进程中的 PyMuPDF 文档访问串行执行，页面预览合并等待中的请求并忽略过期回复，避免快速切换文件后仍显示旧文件内容。

## 安全副本的框选与文字查找

- 单页预览只读取指定页，按实际方向显示。通常生成约 1200 像素宽的 JPEG，长页限制预览高度。没有文字命中的页面也可框选。整份检查区分文字命中和手动选区，列出前 100 个涉及页面，统计和生成覆盖文件内的所有选区。撤销或重做会定位到修改所在页，清空最后一个手动框后不再保留其源文件限制。
- 安全副本界面每行一个词或短语，跳过空行、首尾空白和完全相同的重复项，最多 100 项。多项时列出每项涉及的页数和区域数，点击可看第一处命中所在的原页。跨行命中可能对应多个区域，各项相同位置在总数中只算一次。查找与生成使用[同一版本的搜索参数](https://github.com/pymupdf/PyMuPDF/blob/1.24.9/src/utils.py#L367-L400)。任何一项未找到都会按去重后的序号提示并停止生成，手动处理该项前请删除相应查找词。旧工作流的 `redactText` 继续按单一短语处理。查找内容不写入预设或持久任务参数。
- 新框选以显示页左上角为原点，`relativeRect` 用 0 到 1 的比例表示左、上、右、下四条边。后端使用 [PyMuPDF 的旋转和逆旋转矩阵](https://pymupdf.readthedocs.io/en/latest/classes/page/index.html)换算查找命中和选区位置。旧工作流仍可传未旋转原页的点坐标 `rect`。同一选区不能混用两套坐标。越界、非有限值、空矩形及无法核对旋转坐标的选区会被拒绝。
- 框选需要本次源文件预览返回的 `sourceSignature`。版本标识包括规范路径、文件标识、大小和文件系统时间戳。预览、整份检查及保存前后都会复核，无法识别保留这些属性的原位内容替换。查看单页只要求能够打开 PDF。预检及生成安全副本时依据 [PDF 身份校验结果](https://pymupdf.readthedocs.io/en/latest/classes/document/security.html)核对权限。原件有独立所有者密码时，即使无需打开密码或允许复制，也需在源文件密码栏填写原件的所有者密码。新副本的密码另行设置。
- 打开密码和所有者密码各限 [40 个字符](https://github.com/pymupdf/PyMuPDF/blob/1.24.9/src/__init__.py#L5036)且最多 [127 个 UTF-8 字节](https://github.com/ArtifexSoftware/mupdf/blob/1.24.8/scripts/wrap/classes.py#L1886-L1910)，避免长密码被截断。新设独立所有者密码时，两种密码须不同，保存后分别核对打开权限和管理权限。
- 勾选清除文档信息后，移除 PDF 文件尾部的 `Info` 条目及文档目录的 `Metadata` 条目。对[常规清理方法会跳过的直接嵌入式文档属性](https://github.com/pymupdf/PyMuPDF/blob/1.24.9/src/utils.py#L1148-L1162)也执行清理。发布前重新打开临时副本，核对这两处信息已清除，并检查页数和新密码。
- 查找词按原页预览中可搜索的范围处理。保存后逐页复查，并[扩大文字提取范围](https://github.com/pymupdf/PyMuPDF/blob/1.24.9/src/extra.i#L3219-L3224)，检查[默认裁切框](https://github.com/ArtifexSoftware/mupdf/blob/1.24.8/source/fitz/document.c#L893-L896)外是否仍能检索到相同文字。发现残留时提示页码并停止发布，不自动遮盖预览以外的区域。手动框内的残留文字在写入新水印前核对，未加水印时还会复核临时副本中的框选区域。
- [应用遮盖](https://pymupdf.readthedocs.io/en/latest/classes/page/redaction.html)会移除相交文字和对应的图片像素，并填黑选区。手动框选页还会移除穿过遮盖区域的矢量图形，可能影响相邻字符、表格线和框外图形。若框选与批注或表单控件重叠、涉及页有待应用的旧遮盖标记，或处理后框内仍可提取文字，副本不会发布。
- 页面文字复查不覆盖全部隐藏信息。其他页面仍可能保留共用图片，带标签 PDF 的[结构树替代文字](https://github.com/ArtifexSoftware/mupdf/blob/1.24.8/source/pdf/pdf-op-filter.c#L726-L731)也可能保留。请逐页核对结果，并另行检查附件、批注、脚本、隐藏图层及页面或图片自身的元数据。

## PDF 转 Word 的本地转换边界

- 每份文件独立指定页码，例如 `1-3,5`。留空处理整份文件，页码无效时该文件停止转换。重试保留对应文件的页码和预览版本。读取之前、读取之后以及写完 DOCX 临时文件后检查源文件大小和修改时间。最终文件使用公共输出机制避让重名，转换失败或取消时不发布未完成的 DOCX。
- 可编辑文档按 [PyMuPDF 字符坐标](https://pymupdf.readthedocs.io/en/latest/classes/textpage.html)和[表格网格](https://pymupdf.readthedocs.io/en/latest/classes/page/tables.html)分配文字，单个字符只进入正文或一个单元格。保留字号、颜色、粗体和斜体，普通矩形表格使用 [Word 原生表格](https://python-docx.readthedocs.io/en/latest/api/table.html)。可独立放置的位图按页面可见范围截图。无框表格可能转为普通段落，原字体、复杂矢量图、页眉页脚和多栏阅读顺序无法保证还原。文字会在 Word 中重新排版，实际页数可能变化。
- 带框表格可还原横向、纵向及同时跨行跨列的矩形合并单元格。例如两列共用一个表头时，表头文字可在一个 Word 单元格内编辑。[PyMuPDF 1.24.9 的行数据](https://github.com/pymupdf/PyMuPDF/blob/1.24.9/src/table.py)会在没有新单元格起点的位置留空。PPX 根据实际边框重建网格，只有每个格位都由唯一的矩形覆盖、合并边界对齐时，才按 [Word 合并规则](https://python-docx.readthedocs.io/en/latest/dev/analysis/features/table/cell-merge.html)合并并写入图文。导出提示列出原页码和合并单元格总数。原件的分隔线若被识别器完全漏掉，相邻单元格可能被识别为一个，请对照原件核对。
- 可编辑文档模式下没有可提取文字、页面旋转、竖排、图文叠加或图片跨越实际单元格时，整页按图片保留。表格有空洞、重叠，或合并表格的文字越过实际边框超过 0.5 磅、网格线间距不超过 0.5 磅时，也保留整页图。考虑到 [python-docx 1.1.2 逐行递归合并](https://github.com/python-openxml/python-docx/blob/v1.1.2/src/docx/oxml/table.py)，PPX 将单个合并区域限制在 64 行以内。单表最多 63 列，每页最多 48 张表、2,500 个合并前格位、60,000 字符和 128 张独立图片。超过限制按整页图片处理，结果按原因列出不可编辑的原始页码。整页图片仍无法生成时，该文件停止转换并提示失败页码。
- “识别扫描页”默认沿用原文字层。常规文字页按可编辑文档规则转换，没有文字或仅含编码替代符的页面调用本机 RapidOCR。旧任务没有 `pdfOcrForce` 时保持这一行为。页面仅含页码、水印或错误的隐藏文字层时，默认处理可能漏掉扫描正文。
- 在本机 OCR 工具校对后保存的可搜索 PDF 中，校对文字可能与扫描底图重叠。转 Word 时，若未强制重识别，PPX 会根据 [PyMuPDF 的页面绘制记录](https://pymupdf.readthedocs.io/en/latest/functions.html#Page.get_bboxlog)区分隐藏文字和可见图文。仅当页面未旋转、仅一张底图覆盖至少 90% 页面且短边至少 128 像素、文字均隐藏且位于图内，没有其他绘制内容或批注时，才考虑单独保留文字层。如果文字只在页面上、下各 10% 的边缘区域，或文字行明显重叠、排布过密，也沿用整页图回退规则。
- 沿用的文字层在 Word 内转为可编辑的黑色文字，字号限于 8 至 24 磅。转换说明列出原始页码。底图里的签章、插图和未识别的笔迹不会出现在该页的 Word 正文，仍需核对原件。文字层不完整或有误时可选择重新识别，需保持外观时选择按页保留原貌。
- [Acrobat 对已有文字的 OCR 排障说明](https://helpx.adobe.com/in/acrobat/kb/error-could-perform-recognition-acrobat.html)建议此类文件先按页转成图片再识别。在 PPX 中，勾选“对所有选中页重新识别”即可直接对选中页的可见图像执行 OCR。转换时忽略已有文字层，只生成识别出的行文字，不重建图片、签章或表格网格。可见的页码、水印仍可能一同识别。只想处理其中几页时，先填写页码或看图选页。该开关仅在 `pdfWordMode=ocr` 时生效。
- OCR 识别图按最高 220 DPI、800 万像素和长边 4096 像素限制，比较四个方向，置信度低于 80% 的文字在 Word 中标黄。转换中心检查本地模型，组件不齐时禁用 OCR 选项。运行时若模型不可用、识别失败或没有识别出文字，仍保留该页整页图并说明原因。只输出最终 DOCX，不生成中间 PDF 或逐页图像文件。
- 逐页图片模式按原页方向[分节设置 Word 纸张](https://python-docx.readthedocs.io/en/latest/user/sections.html)，每个选中页插入一张整页图，文字和表格不可直接编辑。三种本地模式插入文档的图片均按最高 144 DPI、约 400 万像素、长边约 4096 像素中的较低上限渲染为 JPEG，超大页面会缩小。图片逐张写入系统临时文件，写入 DOCX 时逐张读取，结束后关闭并清理。
- 结果中的选中页数和无可提取文字页数按源文件统计。沿用扫描底图已有文字层的原页码记入 `reusedPages`，与本次新识别的 `ocrPages` 分开统计。OCR 结果另列含低置信度文字、未识别出文字和识别失败的原始页码，低置信度页属于本次已识别的页面。表格数只统计可编辑表格，图片数包含正文图、单元格图片和整页图。旧工作流未指定 `pdfWordMode` 时继续保留文字段落与分页，所选页均无可提取文字时提示先 OCR。

## 实现位置

`api/pdf.py` 保留现有任务名和桌面桥接入口，增加只读 `pdf_plan_preview`。选页与拆分计划集中在 `api/core/pdf_pages.py`，渲染、压缩、水印与页码在 `api/core/pdf_render.py`，框选预览、遮盖计划及应用在 `api/core/pdf_redaction.py`。文本、内嵌图片和 Word 导出入口在 `api/core/pdf_extract.py`，转换中心通过 `api/core/conversion_pages.py` 复用本地导出，`api/core/pdf_word.py` 处理图文、表格和分节。界面继续使用现有面板和任务中心，未引入新依赖。
