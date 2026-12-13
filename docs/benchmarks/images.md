# 图片与印章图形功能对标

以本次改动前的 `916e141` 为基线，按竞品公开帮助和项目实际处理路径对比。图片工具共七个页签，其中六个用于图片处理，文字识别按 OCR 模块记录。图片格式转换与图片排版 PDF 统一从转换中心进入，旧工作流仍可调用原有接口。

| 入口 | 对标产品与参考能力 | 改动前的差距 | 本次实现 | 仍有差距 |
| --- | --- | --- | --- | --- |
| 批量压缩 `image/compress` | [Lightroom Classic 导出](https://helpx.adobe.com/lightroom-classic/desktop/export-photos/export-files-disk-or-cd.html)可限制文件体积并控制尺寸。[PowerToys Image Resizer](https://learn.microsoft.com/zh-cn/windows/powertoys/image-resizer)提供等比适应、仅缩小和常用尺寸 | 目标体积按固定质量步长尝试，用户不易确认哪张超限、超出多少，无法限定最低可接受质量 | 可按首选质量与质量下限搜索编码结果，允许额外等比缩小需主动勾选。支持最大宽高、单边不限和常用尺寸。按实际成品字节数统计达标数、超出量和总节省量，能只保留未达标的原图再调参数 | 不提供图库管理、专业色彩校样或针对每张图片的独立导出配置。质量与体积并非严格单调，有限次尝试不能保证达到任意上限 |
| 裁剪 `image/crop` | [Photoshop 裁剪工具](https://helpx.adobe.com/photoshop/desktop/crop-resize-transform/crop-straighten/crop-photos.html)支持比例、目标尺寸与构图参考线 | 已有选区和证件照尺寸，照片方向调整、导出前查看实际成品、源文件改变后的核对不完整 | 保留参考线、拖动、方向键、坐标输入和尺寸预设。增加左右转、互换宽高或比例、最大选区、输出格式及打印分辨率，提示放大风险。复用恢复草稿中的有效选区，越界时重新居中。预览时记录原图版本，导出前复核 | 仅单图矩形裁剪，不做透视校正、内容识别填充和自动人像构图 |
| 批量水印 `image/watermark` | [Lightroom Classic 水印编辑器](https://helpx.adobe.com/lightroom-classic/desktop/workspace/using-watermark-editor.html)支持文字或图片、比例缩放、九点定位、边距和透明度 | 字号固定导致不同分辨率上的水印比例不一致，文字边界与半透明叠加可能失真 | 多行文字可按字号或图宽百分比排版，能选择本地字体。图形水印等比缩放，九点定位支持水平和垂直边距，平铺间距可为零。校正字符边界，透明度只应用一次。旋转前先估计画布，减少极细长水印的内存占用 | 缺少阴影、描边和多层水印。字体可显示的字符取决于本地字体文件 |
| 旋转翻转 `image/rotate` | [Photoshop 旋转与翻转](https://helpx.adobe.com/photoshop/desktop/crop-resize-transform/crop-straighten/rotate-or-flip-entire-images.html)区分顺、逆时针和水平、垂直翻转 | 旧版“顺时针 90°”实际调用了逆时针旋转，部分相机照片还存在 EXIF 方向偏差 | 先按显示方向摆正。快捷操作 `rotate90` 为顺时针 90°，`rotate270` 为逆时针 90°。自定义角度沿用正值逆时针，可在旋转后叠加翻转并指定新增边角的颜色 | 未提供按地平线自动拉直、批量无损 JPEG 旋转或图层编辑。依赖旧版反向结果的已有流程应核对快捷操作方向 |
| 图片拼接 `image/concat` | [Photoshop 联系表](https://helpx.adobe.com/photoshop/desktop/app-integrations/create-a-contact-sheet.html)支持网格、按行或按列排列与间距 | 原有横排、竖排和网格，但尺寸混杂时难控制留白，全部图片会同时解码，生成前看不到布局 | 拖动排序，按行或按列排版。支持原尺寸、等宽或等高、完整放入网格、填满裁边，可调间距、留白、裁边方向和背景。缩略预览与成品使用同一几何布局。逐张读图，校验原图版本，显示最终像素尺寸和警告 | 输出单张位图，不保留可编辑图层或自动文件名题注。画布上限为 1 亿像素，JPEG、WebP 另有单边限制 |
| 图片批量命名 `image/rename` | [PowerToys PowerRename](https://learn.microsoft.com/zh-cn/windows/powertoys/powerrename)支持预览、逐项选择和自定义序号 | 只看部分结果，碰到同名或模板错误难以解释。按旧逻辑撤销复制时，即使原图已丢失也可能移除副本 | 新建面板默认复制。可用目录、原名、日期、预览时间或文件修改时间，起始序号允许 0，可设步长、位数与冲突处理。完整预览支持筛选和跨页勾选，取消勾选不会改变其余编号。可查看历史批次并撤销 | 不读取拍摄日期或相机型号。不改目录名，正则替换由文件管理工具提供 |
| 图片格式转换 `conversion/universal`、`image_format_convert` | [XnConvert](https://www.xnview.com/en/batch-image-converter/)支持批量选定格式、输出质量和处理步骤 | 缺少 FlyingMouse 时，转换中心无法把普通照片转成另一种图片格式。旧接口对相机方向、透明通道、CMYK 和索引色的处理不一致，导出 SVG 容易被误解为矢量描摹 | 通用转换可以用本机 Pillow 将静态图片转为 PNG、JPG、WebP 或 BMP，可设有损质量、WebP 无损编码及不透明底色。与图片工具共用方向、透明背景、颜色模式和同名文件处理。旧接口仍可输出图标，SVG 明确标注为内嵌 PNG | 本机静态转换不处理动图、多页图片或多尺寸图标。暂无专业 ICC 色彩管理、RAW 调色、完整元数据迁移或自动矢量描摹 |
| 图片排版 PDF `image_to_pdf` | [Adobe Bridge PDF 联系表](https://helpx.adobe.com/bridge/desktop/fix-and-prep-photos/create-pdf-contact-sheet-in-the-output-workspace.html)支持纸张、网格、边距、间距和预览 | 旧实现把全部页面留在内存中，纸张像素与实际打印尺寸不一致，无法按页预览 | 使用实际纸张尺寸，独立设置四周留白和图间距，每页可放 1、2、4、6 或 9 张。按文件顺序居中适应，不裁边。按页核对排版，导出时复核已预览页面的源图版本。可按用途选择照片、小体积或清晰图文 | 每页采用相同布局，尚无页眉、页脚、题注和逐页模板。图片缩放和白底合成会改变原始像素 |
| 印章图形 `seal/design` | [Illustrator 路径文字](https://helpx.adobe.com/illustrator/desktop/design-with-text/edit-format-text/create-type-on-a-path.html)和 [Inkscape PNG 导出](https://inkscape-manuals.readthedocs.io/en/latest/export-png.html)提供路径排版、像素尺寸、分辨率与背景控制 | 椭圆由圆图整体压扁，文字和五角星同时变形。字体、纹理强度和导出像素宽度难以设置，旧预览容易与新参数混淆 | 文字按实际圆弧或椭圆弧等弧长排布，五角星保持形状。可选择本机中英文字体、椭圆高宽比、纹理强度、透明或白底和 PNG 宽度及 DPI。提示缩字、重叠与打印参考尺寸。预览和导出共用 PNG 编码 | 仅生成普通 PNG 图形，未提供任意路径、逐字字距和可编辑矢量图层 |

## 结果核对与兼容

- 压缩、水印和旋转可以直接指定队列中的样张，不需要重排文件。选区裁剪也可预览成品。效果预览只向后端发送所选图片，经实际处理器在系统临时目录编码，再显示处理前后缩略图、像素和字节数。调整参数或样张后旧预览失效。
- 目标体积按 1 KB 等于 1,024 字节计算。已达标、无需缩放或方向修正的静态 JPEG、PNG 和 WebP 原样另存并保留其元数据。其他图片重新编码，透明图片优先 WebP，缺少编码器时退回 PNG。超限时保留尝试过的最小副本，并标注未达标。按质量导出 PNG 使用无损编码。
- 修改像素的操作按 [Pillow 的 EXIF 方向处理](https://pillow.readthedocs.io/en/stable/reference/ImageOps.html)统一显示方向。图片工具和旧 `image_format_convert` 工作流处理动图或多页图时只取首帧并提示。默认输出新文件，同名时另行编号。选用 JPEG 等不支持透明的输出时，透明处以白色合成。
- 转换中心的本机静态转换使用[共用图片编码器](../../api/core/image_conversion.py)。输入包括 JPG、JPEG、JPE、JFIF、PNG、WebP、BMP、TIF、TIFF、GIF、TGA、ICO、AVIF、QOI 及单图 JPEG 2000（JP2、J2K、J2C、JPC），以本机 Pillow 可读为准。会检查 JPEG 2000 容器类型，排除可能多图的 JPX。目标按本机编码能力提供 PNG、JPG、WebP、BMP，排除同格式。
- 在高级选项选择 PPX 静态转换后，JPG 与有损 WebP 的质量可设为 1 到 100，默认 90。可为 WebP 单独开启[无损编码](https://github.com/python-pillow/Pillow/blob/10.4.0/src/PIL/WebPImagePlugin.py#L294-L325)，保留透明像素的 RGB。PNG 使用无损编码。JPG 和 BMP 使用指定底色合成透明区域，默认白色。转换结果显示像素尺寸和实际编码方式。无损编码只针对转换后的像素，不保证原有色深、色彩空间和元数据不变。
- 本机静态转换逐个判断文件内容。动画、多页图片和含多个图像的 ICO 会被拒绝，原件保留。除帧数外，还会检查 [APNG 类型](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html#apng-sequences)、[WebP 动画标志](https://developers.google.com/speed/webp/docs/riff_container#extended_file_format)与图标目录项数，避免只保存一帧。飞鼠引擎可用的其它格式与动图能力另按引擎处理。
- 对 16 位灰度图片，本机转换为 JPG、BMP 或 WebP 时先将 0 到 65,535 映射至 0 到 255，避免 [Pillow 10.4 直接转 RGB 时截断亮部](https://github.com/python-pillow/Pillow/blob/10.4.0/src/libImaging/Convert.c#L849-L859)。32 位整数或浮点图片需要先确定灰度范围，本机静态转换不自动推算。
- 图片命名继续读取旧版 `image-rename/<批次编号>.json`。批次进行时，先追加预计变更，再追加完成状态，结束后合并为清单。新批次在撤销前核对内容、设备、文件标识、大小和修改时间，撤销复制还要确认原件与副本仍为内容相同的两份文件。发现文件已被替换、原件丢失或最后一项未完整登记时保留相关文件。旧记录缺少文件标识时可查看原路径和处理后路径，需手动核对后移除副本或恢复原名。文件系统复用标识且内容和时间等均相同时，无法区分两份文件。重试复用已确认的原始序号和时间。若从任务中心把失败文件送回面板重新编辑，按新队列重新预览。

## 图片排版 PDF 参数

`image_to_pdf` 按 `files` 顺序排版。纸张 `pageSize` 支持 `a4`、`a5`、`a3`、`letter`、`square`、`slide_16_9`、`custom`。自定义宽高 `customWidth` 与 `customHeight` 为 300 DPI 下的像素，单边 300 至 30,000 像素。方向 `orientation` 支持 `auto`、`portrait`、`landscape`，其中 `auto` 保留纸张原方向。横向时自动交换网格行列。

- `perPage` 可选 1、2、4、6 或 9。`marginMm` 和 `gapMm` 分别为页边距和图间距，单位毫米，均可为零。只填写其中一项时，另一项按 8 毫米页边距或 4 毫米间距补齐。旧流程未传两项时沿用 `margin`，默认每格四周各 36 个 300 DPI 像素，格间为其两倍。
- [Acrobat 的图像压缩说明](https://helpx.adobe.com/nz/acrobat/desktop/create-documents/optimize-pdfs/pdf-optimizer-settings.html)区分照片和纯色插图。PPX 的 `paperQuality` 提供三档。默认 `standard` 用 JPEG 质量 95，最高 300 DPI。发送文件可用 `small`，JPEG 质量 80，最高 150 DPI。截图和线条图可用 `graphics`，缩放至最高 300 DPI 后用 PNG 无损编码。三种方式都按格子大小等比缩小、透明区域填白。自定义纸张始终按 300 DPI 换算物理尺寸，不随质量改变。
- 传入 `dryRun: true` 和从 1 开始的 `previewPage` 即可只预览指定页，默认第 1 页。先检查全部路径是否为文件，只解码当页所需图片。返回 `preview`（PNG 数据地址）、`previewPage`、本页张数 `previewCount`、总页数 `pages`、总张数 `count`、布局 `columns` 和 `rows`、纸张和单格宽高（`pageWidthMm` 等）、`outputName`、`outputDir` 与 `warnings`。不创建目录或 PDF，警告仅覆盖该页已读取的图片，其他页的图像内容仍可能在导出时出错。
- [单页预览](../../gui/src/components/conversion/parts/PaperPreview.vue)只在当前队列保留各页的排版和源图版本摘要。改输出名称或目录仍可沿用原预览，换图、调整顺序或更改版式参数会重置。导出时按页核对路径、文件标识、大小及时间，发现变化会停止发布并提示更新预览。这项检查仅覆盖已预览页，不比较完整文件内容。
- 正式导出每次只处理一张源图，按排版尺寸限制嵌入分辨率。遇到大图时使用 [JPEG 解码缩放](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html#jpeg)，每 24 页或累计估算数据达到 32 MiB（PNG 同时考虑解码像素占用） 后，按页边界分段保存并重新打开临时 PDF，继续[增量保存](https://pymupdf.readthedocs.io/en/latest/document.html)。这些阈值控制写入批次，不代表进程的内存上限。正式结果返回 `file`、`files`、实际文件名、全册警告和版式统计。预览不预占文件名，已有同名文件时以最终返回路径为准。

本对照记录基于官方帮助、代码阅读和静态差异审查。未打开桌面程序、未运行测试，也未实测性能、字体效果或打印结果。
