#!/usr/bin/env python3
# -*- coding: utf-8 -*-
'''
Author: 潘高
LastEditors: 潘高
Date: 2023-04-03 17:42:32
LastEditTime: 2024-02-24 09:36:56
Description: 生成 .iss exe安装包配置文件，需要用到 InnoSetup 软件。
'''

import argparse
import os
import sys

pyappDir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.append(pyappDir)
from config.config import Config

try:
    # 统一从项目根目录 logo.png 生成 Windows 使用的 .ico 图标
    from icon.generate_icons import generate_logo_icons
except Exception:
    generate_logo_icons = None

appName = Config.appName    # 应用名称（展示用）
appNameEN = Config.appNameEN    # 应用名称-英文（用于生成文件夹）
appVersion = Config.appVersion  # 应用版本号
appVersion = appVersion[1:]    # 去掉第一位V
appDeveloper = Config.appDeveloper  # 应用开发者
appBlogs = Config.appBlogs  # 个人博客
rootDir = os.path.dirname(pyappDir)

# 确保 InnoSetup 使用的 logo.ico 由根目录 logo.png 自动生成
if 'generate_logo_icons' in globals() and generate_logo_icons is not None:
    generate_logo_icons()

parser = argparse.ArgumentParser()
parser.add_argument('--output-root', default=os.path.join(rootDir, 'build'))
issDir = os.path.dirname(os.path.abspath(__file__))
outputRoot = os.path.abspath(parser.parse_args().output_root)
try:
    buildDir = os.path.relpath(outputRoot, issDir).replace('\\', '/')
except ValueError:
    buildDir = outputRoot.replace('\\', '/')
logoPath = os.path.relpath(os.path.join(rootDir, 'pyapp', 'icon', 'logo.ico'), issDir).replace('\\', '/')
appISSID = Config.appISSID    # 安装包唯一GUID


# Keep the existing installation summary and launch choices. A registry miss
# is advisory only, including on machines with restricted registry access.
_WEBVIEW2_NOTICE = r'''
[Code]
function HasWebViewClient(const ClientId: String): Boolean;
var
  Key, Version: String;
begin
  Key := 'Software\Microsoft\EdgeUpdate\Clients\' + ClientId;
  Result := False;
  if RegQueryStringValue(HKCU, Key, 'pv', Version) then
    Result := (Trim(Version) <> '') and (Trim(Version) <> '0.0.0.0');
  if not Result then
    if RegQueryStringValue(HKLM32, Key, 'pv', Version) then
      Result := (Trim(Version) <> '') and (Trim(Version) <> '0.0.0.0');
end;

procedure CurPageChanged(CurPageID: Integer);
var
  RuntimePage: String;
begin
  if (CurPageID <> wpReady) or WizardSilent then Exit;
  // Evergreen Runtime, then the preview channels recognized by pywebview 5.4.
  if HasWebViewClient('{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}') or
     HasWebViewClient('{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}') or
     HasWebViewClient('{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}') or
     HasWebViewClient('{65C35B14-6C1D-4122-AC46-7148CC9D6497}') then Exit;

  RuntimePage := 'https://developer.microsoft.com/zh-cn/microsoft-edge/webview2/';
  if Pos(RuntimePage, WizardForm.ReadyMemo.Lines.Text) > 0 then Exit;
  WizardForm.ReadyMemo.Lines.Text :=
    '尚未检测到 Microsoft Edge WebView2 Runtime。可继续安装。' + #13#10 +
    '程序需要该组件显示界面。如未安装，可从微软官网下载。' + #13#10 +
    RuntimePage + #13#10#13#10 + WizardForm.ReadyMemo.Lines.Text;
end;
'''


_OPEN_WITH_TYPES = (
    'pdf', 'doc', 'docx', 'xls', 'xlsx', 'xlsm', 'ppt', 'pptx', 'odt', 'ods', 'odp', 'rtf',
    'jpg', 'jpeg', 'png', 'tif', 'tiff', 'webp', 'bmp',
)


def _open_with_types():
    # Offer PPX in Open With only. Never change the extension's default value
    # or the user's association. Remove only our own values at uninstall.
    rows = []
    for ext in _OPEN_WITH_TYPES:
        rows.append(
            rf'Root: HKA; Subkey: "Software\Classes\.{ext}\OpenWithProgids"; ValueType: string; '
            r'ValueName: "{#MyAppAssocKey}"; ValueData: ""; Tasks: openwith; Flags: uninsdeletevalue uninsdeletekeyifempty'
        )
        rows.append(
            r'Root: HKA; Subkey: "Software\Classes\Applications\{#MyAppExeName}\SupportedTypes"; '
            rf'ValueType: string; ValueName: ".{ext}"; ValueData: ""; Tasks: openwith; Flags: uninsdeletevalue uninsdeletekeyifempty'
        )
    return '\n'.join(rows)


def getIss():
    # Shortcuts start the standard renderer. Bundling a DLL does not enable
    # the legacy --cef command-line flag in pywebview.
    return r'''
; 脚本由 Inno Setup 脚本向导 生成！
; 有关创建 Inno Setup 脚本文件的详细资料请查阅帮助文档！

#define MyAppName "''' + appName + r'''"
#define MyAppVersion "''' + appVersion + r'''"
#define MyAppFolderName "''' + appNameEN + r'''"
#define MyAppPublisher "''' + appDeveloper + r'''"
#define MyAppURL "''' + appBlogs + r'''"
#define MyAppExeName "''' + appName + r'''.exe"
#define MyAppAssocKey "PPX.Toolbox.Document.1"

[Setup]
; 注: AppId的值为单独标识该应用程序。
; 不要为其他安装程序使用相同的AppId值。
; (若要生成新的 GUID，可在菜单中点击 "工具|生成 GUID"。)
AppId={{''' + appISSID + r'''}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
VersionInfoVersion={#MyAppVersion}
;AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
ChangesAssociations=yes
DisableProgramGroupPage=yes
; 移除以下行，以在管理安装模式下运行（为所有用户安装）。
PrivilegesRequired=lowest
OutputDir=''' + buildDir + r'''
OutputBaseFilename={#MyAppName}-V{#MyAppVersion}_Windows
SetupIconFile=''' + logoPath + r'''
Compression=lzma
SolidCompression=yes
WizardStyle=modern
; 安装前关闭正在运行的程序
CloseApplications=yes
CloseApplicationsFilter=*.exe
RestartApplications=yes

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "openwith"; Description: "在 PDF、Office 文档和常用图片的“打开方式”中显示 {#MyAppName}（保留默认应用）"; Flags: unchecked

[Files]
Source: "''' + buildDir + r'''\{#MyAppFolderName}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
; 注意: 不要在任何共享系统文件上使用"Flags: ignoreversion"

[Registry]
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocKey}"; ValueType: string; ValueName: ""; ValueData: "{#MyAppName}"; Tasks: openwith; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocKey}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#MyAppExeName},0"; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\{#MyAppAssocKey}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" -- ""%1"""; Tasks: openwith
Root: HKA; Subkey: "Software\Classes\Applications\{#MyAppExeName}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#MyAppExeName}"" -- ""%1"""; Tasks: openwith; Flags: uninsdeletevalue uninsdeletekeyifempty
''' + _open_with_types() + r'''

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

; 使用 Inno Setup 的原位文件更新和卸载清单。
; 不清空安装目录，也不在新版本文件写入前卸载旧版本。

''' + _WEBVIEW2_NOTICE


# 生成配置文件
with open(os.path.join(issDir, 'InnoSetup.iss'), 'w+', encoding='utf-8-sig') as f:
    f.write(getIss())

