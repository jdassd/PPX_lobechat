#!/usr/bin/env node
/*
 * ensureLibreOffice.js —— init 安装流程的一环：尽力安装 LibreOffice。
 *
 * 背景：
 *   Word 按页处理和转换中心的 Office 排版预览、PDF 导出需要 LibreOffice。
 *   LibreOffice 是系统级应用（非 pip 包），需按平台单独安装：
 *     - macOS  : Homebrew  ->  brew install --cask libreoffice
 *     - Windows: winget / choco
 *     - Linux  : apt -> Writer、Calc、Impress
 *
 * 设计原则（重要）：
 *   LibreOffice 是可选组件。本脚本始终以退出码 0
 *   结束——即使未检测到包管理器、用户拒绝 sudo、或安装失败，也只打印提示而不让 `pnpm run init`
 *   中断。其余功能不受影响。
 */

'use strict'

const { spawnSync } = require('child_process')
const fs = require('fs')
const path = require('path')

const GREEN = '\x1b[32m'
const YELLOW = '\x1b[33m'
const RESET = '\x1b[0m'

function log(msg) {
  console.log(`${GREEN}[LibreOffice]${RESET} ${msg}`)
}
function warn(msg) {
  console.log(`${YELLOW}[LibreOffice]${RESET} ${msg}`)
}

/** 命令是否存在于 PATH。 */
function hasCommand(cmd) {
  const probe = process.platform === 'win32' ? 'where' : 'which'
  const res = spawnSync(probe, [cmd], { stdio: 'ignore' })
  return res.status === 0
}

/** 是否已安装 LibreOffice（PATH 或各平台默认安装路径）。 */
function alreadyInstalled() {
  if (hasCommand('soffice') || hasCommand('libreoffice')) return true
  const candidates = []
  if (process.platform === 'darwin') {
    candidates.push('/Applications/LibreOffice.app/Contents/MacOS/soffice')
  } else if (process.platform === 'win32') {
    candidates.push('C:\\Program Files\\LibreOffice\\program\\soffice.exe')
    candidates.push('C:\\Program Files (x86)\\LibreOffice\\program\\soffice.exe')
  }
  return candidates.some((p) => {
    try {
      return fs.existsSync(p)
    } catch (_) {
      return false
    }
  })
}

/** 执行安装命令，继承 stdio 以便用户看到进度；返回是否成功。 */
function run(cmd, args) {
  log(`执行：${cmd} ${args.join(' ')}`)
  const res = spawnSync(cmd, args, { stdio: 'inherit', shell: false })
  return res.status === 0
}

function installMac() {
  if (!hasCommand('brew')) {
    warn('未检测到 Homebrew，无法自动安装。')
    warn('请手动安装：https://www.libreoffice.org/download/ 或 `brew install --cask libreoffice`')
    return
  }
  if (!run('brew', ['install', '--cask', 'libreoffice'])) {
    warn('Homebrew 安装失败，请稍后手动执行：brew install --cask libreoffice')
  }
}

function installWindows() {
  if (hasCommand('winget')) {
    const ok = run('winget', [
      'install', '-e', '--id', 'TheDocumentFoundation.LibreOffice',
      '--accept-source-agreements', '--accept-package-agreements'
    ])
    if (ok) return
    warn('winget 安装失败，尝试其它方式…')
  }
  if (hasCommand('choco')) {
    if (run('choco', ['install', 'libreoffice-fresh', '-y'])) return
    warn('choco 安装失败。')
  }
  warn('未检测到 winget / choco，无法自动安装。')
  warn('请手动安装：https://www.libreoffice.org/download/')
}

const officeParts = ['writer', 'calc', 'impress']

/** Match the launcher chosen by office_runtime.py, including symlinks under /usr/bin. */
function linuxOffice() {
  const paths = (process.env.PATH || '').split(path.delimiter).filter((dir) => path.isAbsolute(dir))
  paths.push('/usr/bin', '/usr/local/bin')
  const explicit = (process.env.FLYINGMOUSE_LIBREOFFICE_PATH || '').trim().replace(/^"|"$/g, '')
  const candidates = path.isAbsolute(explicit) ? [explicit] : []
  for (const name of ['soffice', 'libreoffice']) {
    candidates.push(...paths.map((dir) => path.join(dir, name)))
  }
  for (const file of candidates) {
    let program
    try {
      if (!fs.statSync(file).isFile()) continue
      fs.accessSync(file, fs.constants.X_OK)
      program = path.dirname(fs.realpathSync(file))
    } catch (_) {
      continue
    }
    const share = path.resolve(program, '../share')
    const missing = officeParts.filter((part) =>
      !['.registry', 'registry'].some((folder) => fs.existsSync(path.join(share, folder, part + '.xcd')))
    )
    if (path.basename(program) !== 'program' ||
        (missing.length === officeParts.length && !fs.existsSync(path.join(share, '.registry')))) {
      return { missing: null, system: false }
    }
    return { missing, system: program === '/usr/lib/libreoffice/program' }
  }
  return { missing: officeParts, system: true }
}

function ensureLinux() {
  const { missing, system } = linuxOffice()
  if (!missing) {
    warn('已找到 LibreOffice，自定义启动器无法确认组件，请检查 Writer、Calc 和 Impress。')
    return
  }
  if (!missing.length) {
    log('已检测到 LibreOffice Writer、Calc 和 Impress。')
    return
  }
  if (!system) {
    warn('已选用独立 LibreOffice，请在同一安装中补齐组件：' + missing.join('、'))
    return
  }
  // Respect an existing headless installation. Do not remove an installed
  // component to satisfy an optional dependency.
  const core = spawnSync('dpkg-query', ['-W', '-f=${db:Status-Status}', 'libreoffice-core-nogui'], {
    encoding: 'utf8', timeout: 5000
  })
  const suffix = core.status === 0 && core.stdout.trim() === 'installed' ? '-nogui' : ''
  const packages = missing.map((part) => 'libreoffice-' + part + suffix)
  if (!hasCommand('apt-get')) {
    warn('请使用发行版包管理器补装 LibreOffice 组件：' + missing.join('、'))
    return
  }
  const args = ['apt-get', 'install', '--no-remove', '-y', ...packages]
  const ok = process.getuid() === 0 ? run(args[0], args.slice(1)) : run('sudo', args)
  if (!ok) {
    warn('可选组件安装失败，请检查系统软件源后执行 sudo ' + args.join(' '))
  } else if (linuxOffice().missing?.length === 0) {
    log('已检测到 LibreOffice Writer、Calc 和 Impress。')
  } else {
    warn('未能确认全部 LibreOffice 组件，请检查本机安装和命令路径。')
  }
}

function main() {
  if (process.env.CI) {
    log('CI 环境，跳过 LibreOffice 安装（仅最终用户运行时可选依赖，不参与构建打包）。')
    return
  }
  if (process.platform === 'linux') {
    try {
      ensureLinux()
    } catch (err) {
      warn('未能补齐 LibreOffice 可选组件：' + err.message)
    }
    return
  }
  if (alreadyInstalled()) {
    log('已检测到 LibreOffice，跳过安装。')
    return
  }
  log('未检测到 LibreOffice，正在为 Word 按页处理和 Office 转 PDF 尝试安装…')
  try {
    if (process.platform === 'darwin') installMac()
    else if (process.platform === 'win32') installWindows()
  } catch (err) {
    warn(`安装过程出现异常：${err && err.message ? err.message : err}`)
  }
  if (alreadyInstalled()) {
    log('LibreOffice 已就绪。')
  } else {
    warn('未找到 LibreOffice。如需 Word 按页处理或 Office 排版导出，请稍后手动安装。')
  }
}

main()
// 始终以 0 退出：LibreOffice 为可选依赖，不应中断 init 流程。
process.exit(0)
