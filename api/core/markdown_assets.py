"""Publish a document's Markdown and the local images produced by the same CLI call."""
from __future__ import annotations

import hashlib
import re
import shutil
import stat
import tempfile
from pathlib import Path

from api.core.context import checkpoint, current_context
from api.core.file_publish import publish_folder
from api.core.outputs import generated_name, output_asset, unique_path

# These are generated names, never paths supplied by the source document.
_IMAGE = re.compile(r'image-[1-9][0-9]*\.(?:png|jpe?g|gif|webp|bmp|tiff?|svg|avif|ico|emf|wmf)(?![a-z0-9])')
# Office's HTML export may leave relative links even when no file was
# delivered. Inspect only references, never resolve paths from document text.
_REFERENCE = re.compile(
    r'!\[(?:\\.|[^\]\\!\r\n]|!(?!\[))*\]\(\s*<?'
    r"""|<img\b[^<>]*?\ssrc\s*=\s*["']?""", re.I,
)
_NONLOCAL = re.compile(r'(?:[a-z][a-z0-9+.-]*:|//|#)', re.I)
_REFERENCE_END = r"""(?=[\s)>"']|$)"""
_REPARSE = getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400)


def _directory(path: Path) -> bool:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISDIR(info.st_mode) or getattr(info, 'st_file_attributes', 0) & _REPARSE:
        raise ValueError('配图目录已变更，无法安全读取图片')
    return True


def watch_version(info):
    return info.st_mtime_ns, info.st_size, info.st_dev, info.st_ino


def _images(directory: Path, versions=None):
    files = {}
    for path in directory.iterdir():
        checkpoint()
        if not _IMAGE.fullmatch(path.name):
            raise ValueError('文档图片名称或格式无法确认，请检查源文档')
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or not info.st_size
                or getattr(info, 'st_file_attributes', 0) & _REPARSE):
            raise ValueError(f'无法确认配图 {path.name} 的文件内容')
        files[path.name] = (info.st_size, info.st_mtime_ns)
        if versions is not None:
            versions[path.name] = watch_version(info)
    return files


def _signature(files):
    return hashlib.sha256(repr(sorted(files.items())).encode('ascii')).hexdigest()


def published_images(primary: Path, signature, versions):
    """Accept only the transient manifest of the bundle just published."""
    if primary.suffix.lower() != '.md' or not signature or not isinstance(versions, dict):
        return {}
    files = {}
    for name, version in versions.items():
        if (not isinstance(name, str) or not _IMAGE.fullmatch(name)
                or not isinstance(version, (list, tuple)) or len(version) != 4
                or not all(isinstance(value, int) for value in version)):
            return {}
        files[name] = (version[1], version[0])
    if _signature(files) != signature:
        return {}
    return {str(primary.parent / 'images' / name): tuple(version) for name, version in versions.items()}


def images_changed(path: Path, signature: str) -> bool:
    # The image directory is always derived from the known primary output.
    # A history record must never select an arbitrary directory to inspect.
    directory = path.parent / 'images'
    try:
        return (path.suffix.lower() != '.md' or not _directory(directory)
                or _signature(_images(directory)) != signature)
    except (OSError, ValueError):
        return True


def _review(entry):
    entry['markdownReview'] = True
    previous = entry.get('warnings') or []
    entry['warnings'] = [*(previous if isinstance(previous, list) else [previous]),
                         '转换引擎未能提供全部外置图片。请对照原件核对 Markdown 中的图片引用。']


def _local_references(line, pattern):
    for reference in _REFERENCE.finditer(line):
        start = reference.end()
        # The generated basename may itself start with a literal '#'.
        match = pattern.match(line, start)
        if match or not _NONLOCAL.match(line, start):
            yield start, match


def publish_markdown(source: Path, destination: Path, root: Path, entry: dict) -> Path | None:
    """Return None for plain Markdown. Never search a shared engine cache for assets."""
    name = Path(entry.get('fileName') or source.name).name
    basename = Path(name).stem + '.assets'
    converted = root / '.engine' / 'converted'
    directory = converted / basename
    pattern = re.compile(r'(?:\./)?' + re.escape(basename + '/') + f'({_IMAGE.pattern})' + _REFERENCE_END)
    if not (_directory(root / '.engine') and _directory(converted) and _directory(directory)):
        # Some installed CLIs expose only the primary download. Do not fetch
        # remote links or guess whether files in a different run are related.
        with source.open(encoding='utf-8', errors='replace') as stream:
            for line in stream:
                checkpoint()
                if next(_local_references(line, pattern), None) is not None:
                    _review(entry)
                    break
        return None

    files = _images(directory)
    if not files:
        _review(entry)
        return None
    bundle = Path(tempfile.mkdtemp(prefix='markdown-', dir=root))
    images = bundle / 'images'
    images.mkdir()
    used = set()
    missing = False

    # A space, parenthesis or '#' in the input name must not break a Markdown
    # link. Use a constant, relative image directory inside each separate folder.
    with source.open(encoding='utf-8', newline='') as original, (bundle / destination.name).open(
            'x', encoding='utf-8', newline='') as output:
        for line in original:
            checkpoint()
            offset = 0
            for start, match in _local_references(line, pattern):
                if start < offset:
                    continue
                if not match or match[1] not in files:
                    missing = True
                    continue
                used.add(match[1])
                output.write(line[offset:start] + 'images/' + match[1])
                offset = match.end()
            output.write(line[offset:])
    if missing or len(used) != len(files):
        _review(entry)
    for image in files:
        checkpoint()
        shutil.copyfile(directory / image, images / image)
    entry['markdownImages'] = len(files)
    versions = {}
    entry['markdownImageSignature'] = _signature(_images(images, versions))
    final = unique_path(destination.with_name(generated_name(destination.stem, '_Markdown')))
    checkpoint()
    publish_folder(bundle, final)
    path = final / destination.name
    # Only the Markdown is a workflow output. Relay the exact image versions
    # separately for one directory scan, without adding them to task history.
    context = current_context()
    if context:
        asset = output_asset(path)
        asset['markdownImageSignature'] = entry['markdownImageSignature']
        if context.add_output(asset):
            context.emit(outputAsset=asset, markdownImageVersions=versions)
    return path
