# PPX - 现代化跨平台桌面工具箱

<p align="center">
  <img src="./logo.png" alt="PPX Logo" width="120" height="120">
</p>

<p align="center">
  <strong>本地优先的图片、文档、表格与文件批处理工作台</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Vue-3.0+-4FC08D?style=flat-square&logo=vue.js&logoColor=white" alt="Vue 3" />
  <img src="https://img.shields.io/badge/Python-3.10-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10" />
  <img src="https://img.shields.io/badge/Pywebview-5.0+-FFD43B?style=flat-square&logo=python&logoColor=blue" alt="Pywebview" />
  <img src="https://img.shields.io/badge/version-2.19.0-2b6fff?style=flat-square" alt="Version 2.19.0" />
  <img src="https://img.shields.io/badge/License-AGPL--3.0-green?style=flat-square" alt="License" />
</p>

---

## 📖 简介

**PPX** 把图片、办公文档、媒体和文件批处理放在同一个桌面工作台。文件默认在本机处理。可将上一步的结果直接送入下一项工具，重复操作可以保存成工作流。

当前分支以 [v2.19.0](docs/releases/v2.19.0.md) 为基线。本轮开发中的改动覆盖 13 个模块、61 个功能入口，详见[逐项竞品对照](docs/benchmarks/README.md)。文档区分已有能力、本轮改动和仍需核对的限制。此处描述源码状态，已发布安装包以对应版本说明为准。

快速定位常见操作可查看[格式转换与选页](docs/benchmarks/conversion.md)、[PDF 页面处理](docs/benchmarks/pdf.md)、[Word 与 Excel](docs/benchmarks/office.md)、[工作区与任务中心](docs/benchmarks/workspace.md)。模块协作约定见[统一工具箱设计方案](docs/toolbox-design.md)。

## ✨ 主要功能

### 📄 文档与数据

- [转换中心](docs/benchmarks/conversion.md)支持混合文件队列、统一或逐份指定目标和页码、图片排版与整份 PDF 合并。PDF 转 Word、带边框的文字表格及规则扫描表格转 Excel、逐页转图和静态图片格式转换均有本机处理方式。文档转 Markdown 可连同引擎生成的配图一起保存。其他格式按本机可用引擎列出。
- [PDF 工具](docs/benchmarks/pdf.md)支持按缩略图选页、重排、旋转、编号、合并、拆分、压缩、提取文字和图片，以及创建安全副本。CAJ 转换限内嵌 PDF 的文档。
- [OCR 与文档中心](docs/benchmarks/documents.md)支持图片和 PDF 文字校对、生成可检索的 PDF、识别表格，以及为本机文档建立增量索引和定位原文。
- [Word 工具](docs/benchmarks/office.md)支持按标题或页码拆分、切割、合并前检查版式、按范围批量替换。实际页码受本机 LibreOffice 排版影响。
- [Excel 工具](docs/benchmarks/office.md)支持预览结构、数据质检、字段映射、多列排序、两表核对、拆分与合并。
- [文本工具](docs/benchmarks/media-text.md)支持 JSON 格式化与查询、大小写转换、去重、批量替换和差异对比。JWT 只在本机解码和检查时间，不验签。

### 🖼️ 图片与媒体

- [图片与印章](docs/benchmarks/images.md)支持批量压缩、裁剪、水印、旋转、拼接、批量命名及图章素材制作。图片转 PDF 在转换中心完成。
- [视频处理](docs/benchmarks/media-text.md)使用 FFmpeg 完成压缩、截取、音频提取与合并。格式转换集中在转换中心。

### 🛠️ 文件与自动化

- [文件批处理](docs/benchmarks/files.md)涵盖搜索、按规则分类、复制、批量改名、查重审查、压缩和选择性解压。删除前先核对清单，再移入 PPX 回收站。
- [自动化工作流](docs/benchmarks/automation.md)可引用前序结果、保存模板、配置失败策略、定时触发或监听目录。运行前检查配置，续跑前核对已完成项目。
- [网页数据采集](docs/benchmarks/automation.md)先核对列表与详情样本，再逐页采集。保存在本机的批次可选列、筛选、去重，导出为 Excel、Word、CSV 或 JSON。

### 🧭 工作台

- 用 `Ctrl/⌘ + K` 搜索工具、具体操作或转换方向，`Ctrl/⌘ + D` 收藏当前操作。工具与能力页面列出缺失组件及受影响的功能。
- [任务中心](docs/benchmarks/workspace.md)可暂停队列、调整等待顺序、核对逐项结果、批量取消或重试，也可将失败的文件带回工具修改参数。导出历史可选择 JSON、摘要 CSV 或逐文件明细 CSV。
- 选择已有成品后可继续处理。交接前核对文件是否仍在原处，支持的目标按格式和数量过滤。接收后可修改参数，再手动执行。
- [设置与维护](docs/benchmarks/maintenance.md)支持本机健康检查、分类备份、重启恢复和诊断报告预览。网页采集的登录会话由用户单独选择是否备份。

## 🏗️ 技术栈

桌面窗口通过 pywebview 调用 Python 服务。前端负责输入、预览和结果核对，任务队列与文件写入由本机服务管理。

| 模块 | 技术选型 | 说明 |
| :--- | :--- | :--- |
| **前端 (GUI)** | **Vue 3** | 渐进式 JavaScript 框架 |
| | **Element Plus** | 基于 Vue 3 的桌面端组件库 |
| | **Vite** | 下一代前端构建工具 |
| | **Sass** | CSS 预处理器 |
| **后端 (Core)** | **Python 3** | 强大的脚本语言，处理所有业务逻辑 |
| | **Pywebview** | 轻量级跨平台 webview 包装器 |
| | **SQLAlchemy** | Python SQL 工具包和 ORM |
| **打包构建** | **PyInstaller** | 将 Python 程序打包为独立可执行文件 |
| | **Inno Setup** | Windows 安装包制作工具 |
| | **dmgbuild** | macOS 磁盘映像构建工具 |

## 🚀 快速开始

### 环境要求

确保你的开发环境已安装以下工具：
- **Node.js** (18+；仅开发和自行构建需要，安装包已内置运行时)
- **pnpm** (8.x+)
- **Python** (3.10)
- **OCR 运行时**（识别功能需要本机模型与推理组件）
- **FFmpeg**（视频处理需要 `ffmpeg` 和 `ffprobe`）
- **LibreOffice**（Word 的实际页码拆分、切割及 Office 转 PDF 版式预览需要）
- **FlyingMouse Format**（内置的上游转换组件，可用格式按实际安装和平台检测）

### 安装步骤

1.  **克隆项目**
    ```bash
    git clone --recurse-submodules https://github.com/jdassd/PPX_lobechat.git
    cd PPX_lobechat
    ```

2.  **初始化项目**
    执行初始化脚本，自动安装前端依赖、创建 Python 虚拟环境并安装所需库。
    ```bash
    # Windows/macOS/Linux
    pnpm run init
    ```

3.  **启动开发环境**
    同时启动前端热更新服务器和 Python 后端。
    ```bash
    pnpm run start
    ```

`pnpm run init` 会准备内置 FlyingMouse 的生产依赖；若克隆时未带子模块，可先运行 `git submodule update --init --recursive`。运行时细节见[转换引擎接入说明](docs/flyingmouse-format-integration.md)。

### 质量检查

```bash
# 前端 ESLint + Python Ruff
pnpm run lint

# Python 标准库 unittest（无需额外测试依赖）
pnpm run test

# 文件兼容、单文件限制、路径去重等接力规则（Node.js 内置测试）
pnpm run test:gui

# 浏览器、本机 API 与真实输出流程，覆盖范围以 tests/e2e 为准
pnpm run test:e2e
```

## 📦 打包指南

PPX 支持构建为对应平台的可执行文件或安装包。

### Windows
```bash
# 构建绿色版文件夹 (推荐测试用)
pnpm run build:folder

# 构建单个 EXE 文件
pnpm run build:pure

# 构建安装包 (需安装 Inno Setup)
pnpm run build:exe
```

### macOS
```bash
# 构建 .app 应用
pnpm run build:macos

# 构建 .dmg 安装盘
pnpm run build:dmg
```

### Linux
```bash
# 构建 .deb 安装包 (仅限 Debian/Ubuntu 系)
pnpm run build:linux
```

*注意：跨平台打包建议使用 GitHub Actions，详情请查看 `.github/workflows/main.yml`。*

## 📂 目录结构

```
PPX/
├── api/                 # Python 业务接口 (后端核心)
│   ├── automation/      # 自动化模块
│   ├── db/              # 数据库模型与操作
│   ├── excel/           # Excel 处理逻辑
│   ├── pdf/             # PDF 处理逻辑
│   └── ...
├── gui/                 # Vue 前端项目
│   ├── src/
│   │   ├── components/  # Vue 组件
│   │   ├── assets/      # 静态资源
│   │   └── ...
├── pyapp/               # Python 应用配置与打包脚本
│   ├── config/          # 全局配置
│   ├── icon/            # 应用图标
│   └── spec/            # PyInstaller 打包配置
├── main.py              # 应用入口文件
├── package.json         # 项目脚本配置
└── README.md            # 项目说明文档
```

## 🤝 贡献与反馈

欢迎提交 Issue 或 Pull Request 来改进 PPX！

- **Issues**: [GitHub Issues](https://github.com/jdassd/PPX_lobechat/issues)

## 📄 非商用说明与开源协议

PPX 面向个人学习、研究及非商业用途，倡议非商用使用，请勿用于软件销售、付费分发或收费服务。

上述说明为项目使用倡议，不修改现有许可证。PPX 自有代码仍采用 [GNU AGPL v3](LICENSE)，代码授权条款以该许可证为准。第三方组件信息见[第三方组件声明](THIRD_PARTY_NOTICES.md)。
