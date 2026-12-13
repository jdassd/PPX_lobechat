"""Find local FFmpeg programs from either a shell or a macOS Finder session."""
from __future__ import annotations

import os
import platform
import sys
from pathlib import Path


def find_video_program(name, which) -> str | None:
    path = which(name)
    if path or sys.platform != 'darwin':
        return path
    # Finder's PATH omits both Homebrew prefixes. Prefer the native build
    # when both Apple Silicon and Intel installations exist.
    folders = ('/opt/homebrew/bin', '/usr/local/bin')
    if platform.machine().lower() not in ('arm64', 'aarch64'):
        folders = folders[::-1]
    for directory in folders:
        program = Path(directory) / name
        if program.is_file() and os.access(program, os.X_OK):
            return str(program)
    return None
