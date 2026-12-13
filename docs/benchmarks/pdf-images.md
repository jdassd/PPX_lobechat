# 通用转换中的 PDF 转图片

转换中心按页渲染 PDF，每份源文件生成一个 ZIP。需要截图式的整页效果时使用此入口。只需文档里的照片、插图时，可用 PDF 工具中的「提取图片」。原有逐页保存独立文件的 `pdf_convert_to_images` 接口继续可用。

| 对比项 | 竞品公开能力 | 改前情况 | 本次实现与差距 |
| --- | --- | --- | --- |
| 批量与页码 | [WPS PDF 转图片指南](https://help.wps.com/c/wps-pdf-conversion/2080534255741718530-guide-to-using-pdf-to-image-in-wps-pdf)支持多份文件、全部或指定页以及逐页输出 | FlyingMouse 依赖 Poppler，选页时由转换中心预先生成临时 PDF，包内图片只保留新的页序 | PPX 直接渲染源 PDF，支持逐文件选页和自定义顺序，文件名保留原页码。每份 PDF 单独打包 |
| 格式与分辨率 | [Acrobat 图片格式](https://helpx.adobe.com/acrobat/desktop/save-export-documents/convert-to-other-formats/pdfs-to-image-formats.html)包括 JPEG、PNG、TIFF 和 JPEG 2000。[WPS 输出质量](https://help.wps.com/c/wps-pdf-conversion/2080534255741718530-guide-to-using-pdf-to-image-in-wps-pdf)提供不同尺寸档位 | 原引擎的图片导出固定为 300 DPI | 新建表单使用本地渲染，默认 150 DPI，可指定 72 至 600 的整数。支持 PNG 和 JPG，JPEG 统一按 JPG 保存。旧工作流未指定模式时保留原引擎 |
| 版式与色彩 | [WPS PDF 转图片](https://vip.wps.cn/privilege_page/privilege_detail?id=pdf2pic)可逐页或合成长图，官方指南还列出灰度、黑白和水印选项 | 以每页一张图片交付 | 保留每页的显示方向及尺寸比例，生成白底 RGB 图片。暂未提供长图、灰度、黑白、水印、透明背景、TIFF 和 JPEG 2000 |

## 输出示例

将 `报告.pdf` 转为 PNG，整份导出时，`报告.png.zip` 中沿用 `page-001.png`、`page-002.png` 等名称。输入 `5,1-2,5` 时，重复页只取第一次，归档顺序如下。

| 包内文件名 | 原 PDF 页码 |
| --- | --- |
| `page-001_p005.png` | 5 |
| `page-002_p001.png` | 1 |
| `page-003_p002.png` | 2 |

序号和页码至少三位，超过三位时分别按所选数量和源文档总页数补齐。页码从 1 开始，空白范围表示全部页。格式错误或越界时，该文件停止导出。页码区间按升序展开，若需要逆序可逐项填写 `5,4,3`。

## 本地渲染与文件保护

- [PyMuPDF 页面渲染](https://pymupdf.readthedocs.io/en/latest/recipes-images.html)会绘制页面及可见批注。PNG 无损保存渲染结果，JPG 使用质量参数 92。提高 DPI 会增加输出像素，无法找回低清扫描件缺失的细节。导出的图片不保留可搜索文字、链接或可交互表单。
- 单页限制为 4,800 万像素，任一边不超过 65,500 像素。渲染前按向上取整后的宽高预判，渲染后再核对实际像素。超限时提示页码，可降低 DPI 重新导出。逐页渲染、编码并分块写入 [ZIP](https://docs.python.org/3.10/library/zipfile.html#zipfile.ZipFile.open)，不在磁盘另存逐页临时图片。压缩包支持 ZIP64，仍需预留整份归档所需的磁盘空间。
- 沿用进程内 PDF 访问锁。打开密码只用于本次读取，不写入归档或输出元数据。**ZIP 和图片均未加密**，原文件需要打开密码时会附带提示。归档成员名只取固定前缀、数字和格式，避免引入源目录或文档内的路径。
- 导出前后比对文件大小和修改时间，有预览记录时一并核对。该校验无法识别大小和修改时间均保持不变的改动。全部页面写完并核对通过后才发布 ZIP，同名自动加序号。取消或出错时清理当前文件的临时归档，保留队列中已完成的其他文件。
- 在结果菜单选择「查看并解压」，在压缩与解压面板点「接收压缩包」即可继续。可先点「查看包内文件」，只解压勾选的页图。

实现位于 [pdf_page_archive.py](../../api/core/pdf_page_archive.py)。原引擎固定分辨率和页名可查 [FlyingMouse 的图片打包逻辑](../../vendor/flyingmouse-format/pdf.js#L710-L722)。本次依据官方资料和源码静态核对，未执行实际转换、界面验证或自动化测试。
