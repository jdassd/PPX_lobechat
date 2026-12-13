# 打包和启动依赖

本次按项目使用的 Python 3.10、pywebview 5.4、PyInstaller 6.12、Vite 4 和 Inno Setup 6 核对安装链。以下记录针对重新构建的安装包，历史安装包保持原样。

| 环节 | 原有缺口 | 本次处理 | 剩余边界 |
| --- | --- | --- | --- |
| Windows 标准安装程序 | 机器缺少 WebView2 时，pywebview 可能退回旧版 MSHTML。项目采用模块脚本，[Vue 3 不支持 IE11](https://vuejs.org/about/faq.html)，安装完成后可能看不到界面 | `pyapp/package/exe/getIss.py` 根据[微软的运行时检测说明](https://learn.microsoft.com/zh-cn/microsoft-edge/webview2/concepts/distribution)检查当前用户与全机注册项，也识别 pywebview 5.4 支持的预览通道。未确认时在[准备安装页](https://jrsoftware.org/ishelp/topic_scriptevents.htm)保留原安装摘要，附上可复制的[微软 WebView2 官方地址](https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/) | 只读注册表，无法确认时仍可继续。不会打开浏览器、下载或安装运行时。静默安装不显示提示，便携版不经过安装页面。注册项不能证明运行时实际可启动 |
| Debian 系 Linux 安装包 | 构建环境安装了 GTK 运行库，生成的包只声明依赖 Python。缺少 WebKit2 类型库时，系统包管理器无法根据已有声明补齐桌面后端 | `pyapp/package/deb/makeDeb.py` 按 [pywebview 的 GTK 安装说明](https://pywebview.flowrl.com/guide/installation.html)声明 Python GI、Cairo 和 GTK 3 依赖。根据 [Debian 候选依赖规则](https://www.debian.org/doc/debian-policy/ch-relationships.html)优先使用 [WebKit2 4.1](https://packages.debian.org/bookworm/gir1.2-webkit2-4.1)，也接受 [WebKit2 4.0](https://packages.debian.org/bookworm/gir1.2-webkit2-4.0)，分别由对应软件包引入 Soup 3.0 或 2.4 | 系统仍须提供可用的桌面会话，CPU 架构和 glibc 须与构建产物兼容。安装后脚本仍只按需刷新应用菜单 |
| Word 合并 | 主文档缺少脚注、编号等部件时，docxcompose 需要从包内读取 XML 模板。原有 python-docx 打包规则仅收集自身模板 | `pyapp/spec/getSpec.py` 使用 [PyInstaller 数据文件收集接口](https://pyinstaller.org/en/v6.12.0/hooks.html#PyInstaller.utils.hooks.collect_data_files)单独收录 `docxcompose/templates` 下的脚注、编号、页眉、页脚和自定义属性模板 | 模板解决的是冻结包资源缺失问题。复杂版式的合并效果仍由文档内容和合并引擎决定 |
| LibreOffice 分组件安装 | Debian 的 [Writer](https://packages.debian.org/bookworm/amd64/libreoffice-writer/filelist)、[Calc](https://packages.debian.org/bookworm/amd64/libreoffice-calc/filelist)、[Impress](https://packages.debian.org/bookworm/amd64/libreoffice-impress/filelist) 分包提供，只有 Writer 也能找到 `soffice` | Debian 安装包通过 `Recommends` 推荐这三项，接受无界面版。源码初始化时在 apt 系统只补装缺失项，保留已有无界面版。应用根据当前安装的组件注册文件分别列出文字、表格和演示文稿的本地 PDF 转换能力 | 可跳过推荐安装。只装 Writer 仍能按页处理 Word。遇到无法静态确认的独立封装或自定义启动器，保留原有转换尝试，实际结果以转换引擎为准 |
| Office 转 PDF 的质量选项 | [LibreOffice 7.3](https://github.com/LibreOffice/core/blob/libreoffice-7.3.7.2/filter/source/pdf/pdffilter.cxx) 会忽略 JSON 选项，[7.4](https://github.com/LibreOffice/core/blob/libreoffice-7.4.0.3/filter/source/pdf/pdffilter.cxx#L75-L80) 开始识别[命令行 PDF 参数](https://help.libreoffice.org/latest/zh-CN/text/shared/guide/pdf_params.html) | 仅为屏幕、打印质量在排版前检查版本，最长等待 10 秒。Windows 使用同一安装的 [soffice.com](https://help.libreoffice.org/latest/zh-CN/text/shared/guide/start_parameters.html)，版本不足或无法确认时提示改用默认质量 | 默认质量、Word 按页处理仍可使用旧版。版本检查不能证明复杂文档在不同字体环境下的排版一致 |
| macOS 视频工具 | 按 [PyInstaller 的说明](https://pyinstaller.org/en/v6.12.0/common-issues-and-pitfalls.html#macos)，Finder 启动的应用通常不包含 Homebrew 命令路径 | 依赖检查、媒体检查及导出统一优先查找系统路径，再检查 Apple Silicon 和 Intel 常用的 `/opt/homebrew/bin`、`/usr/local/bin`，分别确认 ffmpeg 与 ffprobe 可执行 | 仍需自行安装完整 FFmpeg。编码器支持取决于 FFmpeg 实际构建选项 |
| Linux 外部程序 | [PyInstaller 的库路径说明](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#launching-external-programs-from-the-frozen-application)指出，打包环境可能改变系统程序加载的共享库 | 在[任务子进程](../../api/core/context.py)启动前，仅为包外命令恢复原有 `LD_LIBRARY_PATH`，无原值时移除。桌面进程与包内程序保留原环境 | 针对 Linux 冻结包。机器是否已安装正确版本的系统程序和动态库仍需单独确认 |
| macOS 关闭窗口 | [Apple 的窗口关闭说明](https://developer.apple.com/documentation/appkit/nswindow/close%28%29)区分直接关闭和发送关闭请求。[pywebview 5.4 的 Cocoa 后端](https://github.com/r0x0r/pywebview/blob/5.4/webview/platforms/cocoa.py)通过窗口委托发出关闭事件 | PPX 标题栏的关闭按钮通过 AppKit 请求关闭，与系统关闭按钮使用同一套未完成任务和未保存编辑提醒 | 提醒覆盖已登记的编辑状态。程序被强制结束时无法弹出确认 |

## 启动与文件交接

- Windows 安装程序可勾选在「打开方式」中显示工具箱，默认不勾选。依据微软的 [OpenWithProgids 注册方式](https://learn.microsoft.com/en-us/windows/win32/shell/how-to-include-an-application-on-the-open-with-dialog-box)和 [Inno Setup 注册表规则](https://jrsoftware.org/ishelp/topic_registrysection.htm)，[安装生成器](../../pyapp/package/exe/getIss.py)为 19 种办公文档和常用图片格式登记候选应用，不指定默认应用。文件从本机参数传入，打开后不会自动转换。
- Linux 安装包通过[桌面入口生成器](../../pyapp/package/deb/makeDeb.py)写入 `-- %F`，在文件管理器选择使用 PPX 打开时可传入多份本地文件，不带文件也可启动。安装依赖增加 `xdg-utils`，供结果文件的打开和定位操作使用。系统仍需配置相应的默认程序。
- [桌面实例](../../api/core/desktop_instance.py)先按启动目录保留绝对路径，再在后台核对真实文件和重复路径。文件检查不持有交接锁，单次请求内部按原顺序核对，最多同时处理四个请求。不同请求可以先后完成，四个请求都在等待网络盘时，其余请求需等待空位。首次请求在页面开始监听两秒后才完成核对时，文件会加入首页清单，避免编辑过程中突然切换工具。
- 转交给已有窗口的请求由页面确认。第二个进程最多等约 20 秒，原窗口退出释放锁时可接手启动，超时后仍保留未接收的文件请求。确认后清理交接记录，临时占用时稍后重试。窗口正在退出时，尚未确认的请求保留给后续启动，超过一天的请求会过期。核对时无法确认为普通文件的路径不加入清单。
- Linux 和 macOS 在取得屏幕尺寸后，用[窗口边界计算](../../api/system/window_geometry.py)校正超出屏幕的旧尺寸与位置。按 GTK 的首屏原点和 Cocoa 的纵坐标方向换算，Windows 继续沿用原有工作区适配。桌面环境可能限制应用主动调整窗口位置。

正式构建过程中，`build:exe` 调用 `getIss.py` 生成 `InnoSetup.iss`，`build:linux` 调用 `makeDeb.py` 生成 `control`。版本号、应用标识和 Debian 架构以构建时生成的文件为准。

Windows 快捷方式和文件关联使用常规 WebView2 启动路径，不能单凭目录里有 `libcef.dll` 判断已启用其他后端。`build:cef` 复用 Inno Setup 实际需要的目录构建，保留手动的 `--cef` 入口。[CEF Python 66.1 的支持范围](https://github.com/cztomczak/cefpython/releases)未包括项目的 Python 3.10，旧版 CEF 路径不计入本轮支持结果。

仅进行了源码、清单、依赖及差异的静态审阅。未运行测试、编译安装程序、安装软件或操作桌面，实际注册表识别、发行版依赖解析、冻结包启动、网络盘交接和多屏恢复均未实机验收。
