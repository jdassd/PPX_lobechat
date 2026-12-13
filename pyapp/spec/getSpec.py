#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''
Author: 潘高
LastEditors: 潘高
Date: 2022-03-23 09:05:53
LastEditTime: 2024-09-08 20:47:03
Description: 生成 .spec APP 配置文件
'''

import argparse
import os
import shutil
import subprocess
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config.config import Config

try:
    # Generate platform icons from project root logo.png into pyapp/icon/.
    from icon.generate_icons import generate_logo_icons
except Exception:
    generate_logo_icons = None


parser = argparse.ArgumentParser()
parser.add_argument("-m", "--mac", action="store_true", dest="if_mac", help="if_mac")
parser.add_argument("-l", "--linux", action="store_true", dest="if_linux", help="if_linux")
parser.add_argument('--output-root', default='build', help='打包输出目录；验证包可使用独立目录')
args = parser.parse_args()
ifMac = args.if_mac
ifLinux = args.if_linux

projectRoot = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
prepareFlyingMouse = os.path.join(projectRoot, 'pyapp', 'package', 'prepareFlyingMouse.js')
nodeCommand = shutil.which('node')
if not nodeCommand:
    raise RuntimeError('打包内置 FlyingMouse Format 需要 Node.js 18 或更新版本')
subprocess.run([nodeCommand, prepareFlyingMouse], cwd=projectRoot, check=True)

# Ensure icon files are generated from root logo.png before packaging.
if 'generate_logo_icons' in globals() and generate_logo_icons is not None:
    generate_logo_icons()


buildPath = os.path.abspath(args.output_root).replace('\\', '/')
console = False  # show console window
appName = Config.appName  # project name (display)
appCollectName = Config.appNameEN  # dist folder name
version = Config.appVersion  # version string
logoExt = 'icns' if ifMac else 'png' if ifLinux else 'ico'

# Extra binaries and data folders
nodeRuntimeName = 'node.exe' if not ifMac and not ifLinux else 'node'
flyingMouseNode = f"('../../build/flyingmouse-runtime/{nodeRuntimeName}', 'vendor/flyingmouse-runtime'),"
addDll = flyingMouseNode
addModules = (
    "('../../gui/dist', 'web'), ('../../static', 'static'), ('../../licenses/GLWTPL-caj2pdf.txt', 'licenses'), "
    "('../../api/operation_catalog.json', 'api'), "
    "('../../build/flyingmouse-source', 'vendor/flyingmouse-format'), "
    "('../../LICENSE', 'licenses'), ('../../THIRD_PARTY_NOTICES.md', 'licenses')"
)

# SQLAlchemy 的可选 SQL 后端使用动态加载的 SQLite 方言。
hiddenImports = "'sqlalchemy.dialects.sqlite'"


# Common first part of .spec content
def specFirstPart():
    return f'''
# -*- mode: python ; coding: utf-8 -*-

import os
import sys

import PyInstaller.config
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

cryptoHiddenImports = ['Crypto.Cipher.AES', 'Crypto.Cipher.ARC4', 'Crypto.Util.Padding']

# Merging a document can create missing parts from docxcompose's XML templates.
wordDatas = collect_data_files('docxcompose', subdir='templates')

try:
    ocrDatas = collect_data_files('rapidocr')
    ocrBinaries = collect_dynamic_libs('onnxruntime')
    ocrHiddenImports = collect_submodules('rapidocr') + collect_submodules('onnxruntime')
except Exception:
    ocrDatas = []
    ocrBinaries = []
    ocrHiddenImports = []

# Dist directory (relative)
buildPath = '{buildPath}'
PyInstaller.config.CONF['distpath'] = buildPath

# Work path (PyInstaller cache)
cachePath = os.path.join(buildPath, 'cache')
if not os.path.exists(cachePath):
    os.makedirs(cachePath)
PyInstaller.config.CONF['workpath'] = cachePath

# Icon relative path
icoPath = os.path.join('..', 'icon', 'logo.{logoExt}')

# App name and version
appName = '{appName}'
version = '{version}'


a = Analysis(['../../main.py'],
            pathex=[],
            binaries=[{addDll}] + ocrBinaries,
            datas=[{addModules}] + ocrDatas + wordDatas,
            hiddenimports=[{hiddenImports}] + ocrHiddenImports + cryptoHiddenImports,
            hookspath=[],
            hooksconfig={{}},
            runtime_hooks=[],
            excludes=[],
            win_no_prefer_redirects=False,
            win_private_assemblies=False,
            noarchive=False)

# Development databases and retired tool files stay on the user's machine.
# Fresh user databases are created at first launch; SQL migration scripts remain.
def _bundle_data_allowed(entry):
    name = entry[0].replace(chr(92), '/').lower()
    if name.startswith('static/mindmap/'):
        return False
    if name.startswith('static/db/') and not (name.endswith('.sql') or name.endswith('/version')):
        return False
    return not name.endswith('/.dbkey')

a.datas = [entry for entry in a.datas if _bundle_data_allowed(entry)]

# FlyingMouse's prebuilt Node addons must keep their npm directory layout intact.
# Analysis auto-classifies .node/.dylib/.so files as binaries; on macOS that turns
# deeply nested node_modules folders into mixed Frameworks/Resources trees. Restore
# this staged, symlink-free runtime subtree to DATA after Analysis; the standalone
# Node executable remains a BINARY in its own path.
_flying_mouse_prefix = 'vendor/flyingmouse-format'
_flying_mouse_runtime_data = []
_other_binaries = []
if sys.platform == 'darwin':
    for _dest_name, _source_name, _typecode in a.binaries:
        _normalized_dest = _dest_name.replace(chr(92), '/')
        if _normalized_dest == _flying_mouse_prefix or _normalized_dest.startswith(_flying_mouse_prefix + '/'):
            _flying_mouse_runtime_data.append((_dest_name, _source_name, 'DATA'))
        else:
            _other_binaries.append((_dest_name, _source_name, _typecode))
    a.binaries = _other_binaries
    a.datas.extend(_flying_mouse_runtime_data)

pyz = PYZ(a.pure, a.zipped_data)

'''


# Bundle as a single .app (macOS)
def specPackagePartAPP():
    return f'''
exe = EXE(pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=appName,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console={console},
        disable_windowed_traceback=False,
        target_arch=None,  # x86_64, arm64, universal2
        codesign_identity=None,
        entitlements_file=None)
coll = COLLECT(exe,
                a.binaries,
                a.zipfiles,
                a.datas,
                strip=False,
                upx=True,
                upx_exclude=['node.exe', 'node'],
                name='{appCollectName}')
app = BUNDLE(coll,
            name=appName+'.app',
            icon=icoPath,
            version=version,
            bundle_identifier=None)

'''


# Bundle as a single .exe
def specPackagePartEXE():
    return f'''
exe = EXE(pyz,
        a.scripts,
        a.binaries,
        a.zipfiles,
        a.datas,
        [],
        name=appName,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        upx_exclude=['node.exe', 'node'],
        runtime_tmpdir=None,
        console={console},
        disable_windowed_traceback=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=icoPath)

'''


# Bundle as a folder
def specUnpackagePartEXE():
    return f'''
exe = EXE(pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=appName,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=True,
        console={console},
        disable_windowed_traceback=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=icoPath)
coll = COLLECT(exe,
            a.binaries,
            a.zipfiles,
            a.datas,
            strip=False,
            upx=True,
            upx_exclude=['node.exe', 'node'],
            name='{appCollectName}')

'''


# spec output directory
specDir = os.path.dirname(__file__)


if ifMac:
    console = False  # no console window
    # macos.spec
    with open(os.path.join(specDir, 'macos.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specPackagePartAPP())

    console = True  # with console window
    # macos-pre.spec
    with open(os.path.join(specDir, 'macos-pre.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specPackagePartAPP())
elif ifLinux:
    # For Linux, use English name as executable name to avoid conflicts with deb packaging
    appName = appCollectName
    console = False  # no console window
    # linux.spec
    with open(os.path.join(specDir, 'linux.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specPackagePartEXE())

    console = True  # with console window
    # linux-pre.spec
    with open(os.path.join(specDir, 'linux-pre.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specPackagePartEXE())
else:
    console = False  # no console window
    # windows.spec
    with open(os.path.join(specDir, 'windows.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specPackagePartEXE())
    # windows-folder.spec
    with open(os.path.join(specDir, 'windows-folder.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specUnpackagePartEXE())

    console = True  # with console window
    # windows-pre.spec
    with open(os.path.join(specDir, 'windows-pre.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specPackagePartEXE())
    # windows-folder-pre.spec
    with open(os.path.join(specDir, 'windows-folder-pre.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specUnpackagePartEXE())

    console = False  # no console window
    # add missing cef binaries
    addDll = flyingMouseNode + """
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/icudtl.dat', './'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/natives_blob.bin','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/subprocess.exe','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/libcef.dll','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/chrome_elf.dll','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/v8_context_snapshot.bin','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/cef.pak','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/cef_100_percent.pak','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/cef_200_percent.pak','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/cef_extensions.pak','./'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/icudtl.dat', './cefpython3'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/natives_blob.bin','./cefpython3'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/locales/en-US.pak','./locales'),
        ('../../pyapp/pyenv/pyenvCEF/Lib/site-packages/cefpython3/locales/zh-CN.pak','./locales')
    """
    # windows-cef.spec
    with open(os.path.join(specDir, 'windows-cef.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specPackagePartEXE())
    # windows-folder-cef.spec
    with open(os.path.join(specDir, 'windows-folder-cef.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specUnpackagePartEXE())

    console = True  # with console window
    # windows-pre-cef.spec
    with open(os.path.join(specDir, 'windows-pre-cef.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specPackagePartEXE())
    # windows-folder-pre-cef.spec
    with open(os.path.join(specDir, 'windows-folder-pre-cef.spec'), 'w+', encoding='utf-8') as f:
        f.write(specFirstPart() + specUnpackagePartEXE())

