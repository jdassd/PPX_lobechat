"""Shared, file-only discovery of the LibreOffice command-line launcher."""
from __future__ import annotations

import os
import platform
import sys
from pathlib import Path

from pyapp.config.config import Config


_OFFICE_ENV = 'FLYINGMOUSE_LIBREOFFICE_PATH'
_MAC_PROGRAM = Path('LibreOffice.app/Contents/MacOS')
_COMPONENTS = ('writer', 'calc', 'impress')


def _settings(environment):
    if sys.platform == 'win32':
        # os.environ is case-insensitive on Windows, plain child env dicts aren't.
        return {key.upper(): value for key, value in environment.items()}
    return environment


def _portable_programs(root):
    yield root / 'LibreOfficePortable/App/libreoffice/program'
    yield root / 'App/libreoffice/program'
    yield root / 'program'


def _mac_programs(folder):
    arch = 'arm64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x64'
    yield folder / 'engines' / ('darwin-' + arch) / 'libreoffice' / _MAC_PROGRAM
    yield folder / 'libreoffice' / _MAC_PROGRAM


def _engine_directories(runtime, settings):
    """Respect the selected CLI's bundled tools before looking at machine installs."""
    cwd = runtime.get('cwd')
    if not cwd:
        cwd = Path(Config.codeDir) / 'vendor/flyingmouse-format'
    root = Path(cwd)
    installed = runtime.get('mode') == 'installed'
    if sys.platform == 'win32':
        if installed and any(part.casefold() == 'windowsapps' for part in root.parts):
            # The Store app initializes a writable copy in its own process.
            if settings.get('LOCALAPPDATA'):
                yield from _portable_programs(Path(settings['LOCALAPPDATA']) / 'FlyingMouseFormat/engines/libreoffice')
            return
        folder = root / ('resources' if installed else 'bin')
        yield from _portable_programs(folder / 'libreoffice')
    elif sys.platform == 'darwin':
        folder = root.parent / 'Resources' if installed else root / 'bin'
        yield from _mac_programs(folder)
    else:
        yield root / 'bin/libreoffice/program'


def _system_directories(settings):
    # Do not implicitly search the process working directory. Only absolute
    # PATH entries work the same way from PPX and the child CLI's own cwd.
    for entry in settings.get('PATH', '').split(os.pathsep):
        directory = Path(entry.strip().strip('"'))
        if not directory.is_absolute():
            continue
        yield directory
        if sys.platform == 'win32':
            if directory.name.casefold() == 'libreofficeportable':
                yield directory / 'App/libreoffice/program'
            elif directory.name.casefold() == 'libreoffice':
                yield directory / 'program'
    if sys.platform == 'win32':
        for key in ('PROGRAMW6432', 'PROGRAMFILES', 'PROGRAMFILES(X86)'):
            if settings.get(key):
                yield Path(settings[key]) / 'LibreOffice/program'
        yield Path(r'C:\Program Files\LibreOffice\program')
        yield Path(r'C:\Program Files (x86)\LibreOffice\program')
        if settings.get('LOCALAPPDATA'):
            local = Path(settings['LOCALAPPDATA'])
            yield local / 'Programs/LibreOffice/program'
            # PPX's Node runtime can be selected even if a separate copy of
            # FlyingMouse already has a usable portable installation.
            for app in ('FlyingMouse Format', 'flyingmouse-format'):
                yield from _portable_programs(local / 'Programs' / app / 'resources/libreoffice')
            yield from _portable_programs(local / 'FlyingMouseFormat/engines/libreoffice')
    elif sys.platform == 'darwin':
        locations = [Path('/Applications')]
        if settings.get('HOME'):
            locations.append(Path(settings['HOME']) / 'Applications')
        for location in locations:
            yield location / _MAC_PROGRAM
        for location in locations:
            yield from _mac_programs(location / 'FlyingMouse Format.app/Contents/Resources')
    else:
        yield Path('/usr/bin')
        yield Path('/usr/local/bin')


def _executable(path):
    try:
        return path.is_absolute() and path.is_file() and os.access(path, os.X_OK)
    except (OSError, ValueError):
        return False


def find_libreoffice(runtime, environment=None) -> str:
    """Look up a usable path without launching Office, Node or Electron."""
    settings = _settings(os.environ if environment is None else environment)
    explicit = settings.get(_OFFICE_ENV, '').strip().strip('"')
    if explicit:
        candidate = Path(explicit)
        if not candidate.is_absolute() and runtime.get('cwd'):
            candidate = Path(runtime['cwd']) / candidate
        if _executable(candidate):
            return str(candidate)
    directories = dict.fromkeys((*_engine_directories(runtime, settings), *_system_directories(settings)))
    # The CLI's --version probe needs console output. Use the Windows GUI
    # launcher only when no console launcher is available.
    names = ('soffice.com', 'soffice.exe', 'libreoffice.exe') if sys.platform == 'win32' else ('soffice', 'libreoffice')
    for name in names:
        for directory in directories:
            candidate = directory / name
            if _executable(candidate):
                return str(candidate)
    return ''


def office_components(command: str) -> dict[str, bool | None]:
    """Check the selected install only. Unknown wrapper layouts remain usable."""
    if not command:
        return dict.fromkeys(_COMPONENTS, False)
    try:
        program = Path(command).resolve().parent
        if program.name == 'MacOS':
            registries = [program.parent / 'Resources/registry']
        elif program.name.casefold() == 'program':
            share = program.parent / 'share'
            # Debian splits the filter registrations across the three packages.
            # Its public registry can be a symlink into /etc/libreoffice.
            registries = [share / '.registry', share / 'registry']
        else:
            registries = []
        present = {
            part: any((folder / (part + '.xcd')).is_file() for folder in registries)
            for part in _COMPONENTS
        }
        if any(present.values()) or any(folder.name == '.registry' and folder.is_dir() for folder in registries):
            return present
    except (OSError, RuntimeError, ValueError):
        pass
    return dict.fromkeys(_COMPONENTS)


def office_console_command(command: str) -> str:
    """Never ask the Windows GUI launcher for --version: it can allocate a console."""
    if sys.platform != 'win32':
        return command
    launcher = Path(command)
    if launcher.name.casefold() == 'soffice.com':
        return command
    if launcher.name.casefold() in {'soffice.exe', 'libreoffice.exe'}:
        console = launcher.with_name('soffice.com')
        if _executable(console):
            return str(console)
    return ''


def flyingmouse_environment(environment, runtime) -> dict:
    """Only supplement a CLI that has neither an explicit nor its own launcher."""
    child = dict(environment)
    settings = _settings(child)
    if settings.get(_OFFICE_ENV, '').strip() or runtime.get('mode') == 'installed':
        # Installed Electron builds manage their own platform-specific resources.
        return child
    if sys.platform == 'win32' and any(_executable(folder / 'soffice.com')
                                      for folder in _engine_directories(runtime, settings)):
        return child
    command = find_libreoffice(runtime, settings)
    if command:
        child[_OFFICE_ENV] = command
    return child
