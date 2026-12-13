# 转换中心

## 参照与取舍

| 操作 | 公开依据 | 原先的不便 | 本轮做法 |
| --- | --- | --- | --- |
| PDF 与 Word 互转 | WPS 的 [PDF 转 Word](https://help.wps.com/c/wps-pdf-conversion/2080534255330676738-guide-to-using-pdf-to-word-feature-in-wps-pdf?entry=category)、[扫描件识别](https://www.wps.com/feature/pdf-to-word-converter/)和 [Word 转 PDF](https://www.wps.com/feature/word-to-pdf/)提供添加多个文件、选页和导出设置。 | 入口按泛化格式组织，不能直接挑页。缺少主转换引擎时，已有的文档能力也用不上。 | 预选转换方向，统一或逐份选页。支持本机可编辑内容、扫描页识别和整页图片。可用 LibreOffice 时可预览排版并指定 PDF 图片质量。 |
| PDF 转 Excel 和图片 | 参见 [WPS 表格转换与 Acrobat 导出](pdf-excel.md)和[逐页转图](pdf-images.md)。 | 两个方向均依赖外部引擎，工作簿难与原页对应，转图分辨率固定。 | 带边框的文字表格可逐表、逐页保存或按相同表头合并。规则扫描表格可用 OCR 提取，低置信度单元格标黄，工作簿内附来源记录。逐页转图支持指定分辨率，按原文件分别打包。 |
| 图片合成 PDF | WPS [图片转 PDF](https://help.wps.com/c/wps-pdf-conversion/2080534267800342530-guide-to-using-image-to-pdf-feature-in-wps-pdf?entry=category)提供图片排列和页面设置。 | 一图一页和打印排版需要不同入口。 | 统一队列中选原图尺寸或纸张排版。纸张模式支持设置纸型、方向、边距、图间距和每页张数，按页预览。详见[图片排版说明](images.md)。 |
| 整份合并 | Acrobat 支持[在同一清单中合并文件](https://helpx.adobe.com/acrobat/desktop/edit-documents/combine-files/combine-files.html)和[调整顺序](https://helpx.adobe.com/acrobat/desktop/edit-documents/combine-files/rearrange-combined-files.html)。 | 完整合并与按页合并有两份独立队列，改用选页时要再找文件。 | 完整合并仍可直接使用。需要选页、打开密码或书签时，可按当前顺序将已选文件送到 PDF 合并。已存在的同路径文件沿用目标队列中的位置。 |
| 转换引擎与说明 | [CloudConvert 转换操作](https://cloudconvert.com/docs/operations/convert-files)按输入、输出格式和引擎区分可用参数。 | 静态格式表不能代表当前机器的实际能力。 | 先按本地扩展名查询可用目标，再检查逐项选择。缺少组件时指出受影响的方向，保留可独立使用的功能。PPX 在本机处理文件，不向参照产品提交文件。 |

## 实际操作

1. 在通用转换中选「PDF 转 Word」，或按 Ctrl / ⌘ + K 搜索「PDF 转 Word」。可单独收藏转换方向。队列内已有文件时需先确认是否应用，其他格式与顺序会保留。添加一批文件后可以分别选页。如果只需要每份的前两页，可把统一页码填成 `1-2`。其中一份需要再取签字页，可单独改成 `1-2,8`。单独指定空范围表示该文件全部页，恢复统一后会继续跟随统一设置。 从任务保存为工作流后，逐项页码留空表示沿用统一设置，勾选「全部页」表示该文件单独导出全文。
2. 使用「看图选页」可按缩略图勾选，支持跨屏、奇偶页和反选。页码按选择顺序输出，区间内部升序，重复页保留第一次。预览后源文件大小或修改时间变化时需重新核对。手写页码在没有原件页数时先检查语法，越界的文档单独报错。
3. PDF 转 Word 时，普通图文选择可编辑模式，扫描件选择 OCR，需要保留外观选择整页图片。整页图片内的文字不能直接编辑。版式、表格、扫描页的具体限制见 [PDF 转 Word](pdf.md)。禁止复制的 PDF 需要所有者密码才能提取。打开密码和权限密码只用于本次处理，转换后的副本不继承密码，涉及密码的任务不能直接从历史重放。
4. 选择 Word、Excel 或演示文稿转 PDF 时，支持的本机格式按 LibreOffice 排版。表格的打印区域、分页和系统字体会影响页数。小体积模式请求 JPEG 质量 75 和 150 DPI，清晰模式请求无损图片且不降低分辨率，依据 [LibreOffice 导出参数](https://help.libreoffice.org/latest/en-US/text/shared/guide/pdf_params.html)。这些设置不能提高原图清晰度或保证成品大小。两种自定义质量要求 LibreOffice 7.4 或更高版本。旧版本可选默认质量。实际可用的文字、表格和演示组件分开判断，详见[安装与启动](packaging.md)。 同一批次中仅能由外部引擎排版的格式会提前列明，按标准质量处理。所列扩展名随任务和工作流的 `officePdfStandardTypes` 保存。
5. 没有共同目标时可按源格式分组或逐文件指定。逐页转图等实际输出 ZIP 的方向会注明压缩包。本机转图默认 150 DPI，可在 72–600 DPI 之间指定整数值。旧工作流保留原引擎方式。队列只有 ZIP 可用时不会把它当作默认转换方向。失败后可保留失败输入再调整，已成功文件继续留在结果目录。
6. PDF 转 Excel 选「按页」可让同一张原稿上的多张表留在同一张工作表。多份同表头清单需要合并时，可选按表头合并。扫描表格使用 OCR 后，先看提取记录和黄色单元格。表格太不规则时可用[表格 OCR](documents.md)对照原图校正行列。
7. 批量任务可单独筛选「待核对」或「失败」。已生成的文档如果部分页面只保留整页图片、识别失败或未找到表格，会在结果中列出原因。待核对的内容已有成品，重试失败项时不会重复生成。 取消或中断后仍显示已发布的文件，按逐文件记录还原现有转换说明。工作流续跑会合并前后两次文档的识别失败计数。

## 实现约束

- [转换服务](../../api/format_center.py)按文件记录成败。每次最多 10,000 个输入、200 种源扩展名。普通成品按文件保存。 完全相同的重复输入只转换一次。通过目录链接重复选中同一文件、相同输入指定不同页码或同一格式映射到多个目标时，处理开始前会提示核对，避免混用页码和目标。
- [Markdown 配图](../../api/core/markdown_assets.py)只读取本次转换生成的图片，随正文一起保存到独立文件夹。移动或分享时请保留同级 `images` 目录。没有图片的文档仍只输出一个文件。引擎未交付图片但留下可识别的失效引用时会提示核对。若磁盘不支持防覆盖的目录重命名，则提示更换输出位置。
- [Office 排版](../../api/core/office_pdf.py)复用独立的 LibreOffice 用户目录。看图选页只缓存当前一份不超过 32 MiB 的预览 PDF，关闭即释放。更大的预览切换页码时要重新排版。预览不在正式目录发布成品。
- 内置版和源码版 FlyingMouse 使用本机 LibreOffice 时，分别检查 Writer、Calc 和 Impress。确认缺少某一组件时，转换中心不列出该组件负责的 PDF 转换方向。独立安装版可自带排版组件，保留该引擎自身报告的可用目标。
- 直接使用 LibreOffice 时，预览、标准质量和两种自定义质量共用[文档结构检查](../../api/core/office_ooxml.py)。存在缺页风险的 DOCX 先在临时目录另存，再按所选质量生成 PDF。建议对照原件核对最后一页、公式和交叉引用，详见 [Word 本机排版说明](office.md#本机排版与缺页检查)。
- DOCX、XLSX、XLSM、PPTX 中非空但 CRC 校验值为零的部件会逐一校验。若内容损坏或文档需要打开密码，工具会提示检查原件并另存副本。不会修改原文件或重写校验值来掩盖损坏。
- [选页处理](../../api/core/conversion_pages.py)对 PDF 源按页提取后再交给转换器，对办公文档先生成临时 PDF 再选页。表单由[转换选项](../../gui/src/components/conversion/parts/PdfConversionOptions.vue)和[缩略图选择器](../../gui/src/components/shared/PdfPagePicker.vue)共同管理。
- [静态图片转换](../../api/core/image_conversion.py)按本机编解码能力补全 PNG、JPG、WebP 和 BMP 目标，排除同格式。默认优先用 FlyingMouse，只有需要本机转换的图片交给 PPX。指定 PPX 后可设 JPG 和 WebP 质量、WebP 无损编码、JPG 和 BMP 透明区域底色。动图和多帧文件会单独报错。详见[图片处理](images.md)。
- 其它格式和原尺寸图片合成仍取决于 FlyingMouse 及其本机组件。按纸张排版使用 PPX 本地实现。不同方式支持的图片类型不完全相同，界面会列出无法使用的类型。
