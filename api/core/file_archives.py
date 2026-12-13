"""Archive inventory, selective extraction and guarded publication."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import time
import zipfile
from pathlib import Path

from api.core.archive_entries import ArchiveNames, iter_archive_entries
from api.core.context import (
    TaskCancelled,
    checkpoint,
    iter_progress,
    operation_directory,
    publish_output,
    record_inputs,
    record_item,
    run_process,
)
from api.core.file_batch import PlanRow, TargetNames, check_child, checked_source, file_version, reviewed_positions
from api.core.file_rename import validate_leaf
from api.core.file_search import check_user_directory, is_link
from api.core.outputs import atomic_output, output_asset
from api.utils import api_success, ensure_file_path, format_bytes

_ZIP_LEVELS = {'store': 0, 'fast': 1, 'normal': 6, 'max': 9}


def _pack_version(path):
    metadata = path.lstat()
    if is_link(metadata) or not (stat.S_ISREG(metadata.st_mode) or stat.S_ISDIR(metadata.st_mode)):
        raise ValueError(f'归档来源已改变：{path}')
    if stat.S_ISDIR(metadata.st_mode):
        return metadata.st_dev, metadata.st_ino, 0, None, None
    return file_version(metadata)


def _verify_pack(path, expected):
    checkpoint()
    if _pack_version(path) != expected:
        raise ValueError(f'文件在归档期间发生变化，请重新选择：{path}')


def _encrypted_zip(seven_zip, temporary, entries, password, level):
    # Old workflows can still request a password-protected ZIP. The external
    # engine must see exactly the validated layout, never an unfiltered folder.
    with operation_directory(prefix='ppx-zip-input-') as staging:
        for path, name, version in iter_progress(entries, '正在准备加密 ZIP'):
            _verify_pack(path, version)
            target = Path(staging) / name
            if path.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
            _verify_pack(path, version)
        command = [seven_zip, 'a', '-tzip', '-y', f'-p{password}', '-mem=ZipCrypto',
                   f'-mx={level}', str(temporary), '--', '.']
        try:
            result = run_process(command, cwd=staging, timeout=3600)
        except TaskCancelled:
            raise
        except Exception:
            # Process errors may embed the password-bearing command line.
            raise RuntimeError('调用 7-Zip 创建加密 ZIP 失败') from None
        if result.returncode:
            raise RuntimeError('调用 7-Zip 创建加密 ZIP 失败，请确认输出目录可写')


def pack_files(options, py7zr):
    items = options.get('items') or []
    if not isinstance(items, list) or not items:
        raise ValueError('请至少选择一个文件或文件夹')
    paths = []
    for item in items:
        raw = item.get('path') if isinstance(item, dict) else item
        if not raw:
            raise ValueError('归档来源缺少文件路径')
        paths.append(Path(raw).expanduser().absolute())
    base_dir = options.get('baseDir') or None
    if base_dir and not options.get('outputDir'):
        raise ValueError('保留相对路径时请明确选择输出目录')
    fmt = str(options.get('format') or 'zip').lower()
    if fmt not in {'zip', '7z'}:
        raise ValueError('当前仅支持 ZIP 和 7Z')
    output = Path(options.get('outputDir') or paths[0].parent).expanduser().absolute()
    check_user_directory(output)
    if output.exists() and not output.is_dir():
        raise ValueError('输出路径不是目录')
    name = options.get('archiveName') or f'archive_{int(time.time())}'
    if not isinstance(name, str) or name in {'.', '..'} or any(symbol in name for symbol in '/\\:'):
        raise ValueError('压缩包名称只能是文件名，不能包含目录')
    suffix = f'.{fmt}'
    filename = name if name.lower().endswith(suffix) else name + suffix
    target = output / validate_leaf(filename)
    planned = PlanRow(0, paths[0], 'archive', target)
    names = TargetNames(output)
    names.reserve(planned, 'rename')
    target = planned.target
    password = options.get('password') or None
    level = _ZIP_LEVELS.get(options.get('zipLevel') or 'normal')
    if fmt == 'zip' and level is None:
        raise ValueError('ZIP 压缩级别无效')
    if fmt == '7z':
        if py7zr is None:
            raise ImportError('缺少 py7zr 依赖，无法创建 7Z')
        if options.get('encryptNames') and not password:
            raise ValueError('隐藏文件名需要先填写 7Z 密码')
    if fmt == 'zip' and password:
        seven_zip = shutil.which('7z') or shutil.which('7za') or shutil.which('7zz')
        if not seven_zip:
            raise OSError('未检测到 7-Zip，暂不支持 ZIP 密码压缩，请改用 7Z 格式或安装 7-Zip')

    entries = []
    total = 0
    folders = 0
    destination = output.resolve()
    fingerprint = hashlib.sha256(json.dumps([str(target), str(destination), fmt]).encode())
    files_only = bool(options.get('_retryFilesOnly'))
    stats = {'skippedInternal': 0}
    for path, member in iter_archive_entries(paths, base_dir=base_dir, exclude=[target],
                                             files_only=files_only, stats=stats):
        version = _pack_version(path)
        if files_only and version[3] is None:
            raise ValueError(f'归档来源已变为目录，请重新预览：{path}')
        entries.append((path, member, version))
        total += version[2]
        folders += int(version[3] is None)
        fingerprint.update(json.dumps([str(path), member, version]).encode())
    if not entries:
        raise ValueError('没有可归档的文件或空文件夹')
    stats.update(fileCount=len(entries) - folders, folderCount=folders, sourceBytes=total,
                 sourceSizeText=format_bytes(total), archiveName=name, plannedPath=str(target))
    if options.get('dryRun'):
        members = [{'path': str(path), 'name': member, 'size': version[2], 'directory': version[3] is None}
                   for path, member, version in entries]
        return api_success('归档预览', dryRun=True, members=members, fingerprint=fingerprint.hexdigest(), **stats)
    if 'fingerprint' in options and options['fingerprint'] != fingerprint.hexdigest():
        raise ValueError('归档文件或目标位置已改变，请重新预览')

    if output.resolve() != destination:
        raise ValueError('压缩包输出目录已改变，请重新预览')
    with atomic_output(target) as (temporary, final):
        if target != final:
            raise FileExistsError('目标文件已被占用，请重新选择压缩包名称')
        if fmt == 'zip' and password:
            _encrypted_zip(seven_zip, temporary, entries, password, level)
        else:
            if fmt == 'zip':
                handler = zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED if level else zipfile.ZIP_STORED,
                                          compresslevel=level or None, strict_timestamps=False)
            else:
                handler = py7zr.SevenZipFile(temporary, 'w', password=password,
                                            header_encryption=bool(options.get('encryptNames')))
            with handler:
                for path, member, version in iter_progress(entries, '正在压缩文件'):
                    _verify_pack(path, version)
                    handler.write(path, arcname=member)
                    _verify_pack(path, version)
        if output.resolve() != destination:
            raise ValueError('压缩包输出目录已改变，已停止发布')
    size = final.stat().st_size
    return api_success('压缩完成', file=str(final), size=size, sizeText=format_bytes(size), **stats)


def _archive_members(handler, zip_format):
    names = ArchiveNames()
    entries = []
    for index, member in enumerate(handler.infolist() if zip_format else handler.files):
        if zip_format:
            member_type = stat.S_IFMT(member.external_attr >> 16)
            if member_type not in {0, stat.S_IFREG, stat.S_IFDIR}:
                raise ValueError('压缩包包含链接或特殊文件，未提取')
            folder = member.is_dir()
            size, crc = member.file_size, member.CRC
        else:
            if (member.is_symlink or member.is_junction or member.is_socket
                    or member.st_fmt not in {None, 0, stat.S_IFREG, stat.S_IFDIR}):
                raise ValueError('压缩包包含链接或特殊文件，未提取')
            folder = member.is_directory
            size, crc = member.uncompressed, member.crc32
        raw = member.filename.replace('\\', '/')
        if folder and raw in {'.', './'}:
            continue
        name = names.claim(raw, folder, index)
        entries.append((member, name, folder, size, crc))
    # Materialize parent paths only for selected files. A genuinely empty
    # directory remains selectable and survives round trips.
    return [item for item in entries if not item[2] or item[1].casefold() not in names.parents]


def _unpack_plan(handler, zip_format, output, archive, version, options):
    entries = _archive_members(handler, zip_format)
    if not entries:
        raise ValueError('压缩包中没有可提取的文件或空文件夹')
    names = TargetNames(output, resolved_root=output.resolve())
    for _info, name, _folder, _size, _crc in entries:
        names.reserved.update(output / parent for parent in Path(name).parents if parent.parts)
    policy = 'skip' if options.get('conflictPolicy') == 'skip' else 'rename'
    reviewed = None
    if not options.get('dryRun') and 'review' in options:
        reviewed = reviewed_positions(options['review'])
    rows = []
    for index, (info, name, folder, size, crc) in enumerate(entries):
        checkpoint()
        target = output / name
        row = PlanRow(index, Path(name), 'extract', target)
        row.version = (str(archive), version, size, crc, folder)
        try:
            if folder and target.is_dir():
                row.status, row.reason = 'skipped', '同名目录已存在'
            else:
                names.reserve(row, policy)
                if folder and row.status == 'pending':
                    row.reason = '空文件夹' + ('，' + row.reason if row.reason else '')
        except (ValueError, OSError) as exc:
            row.status, row.reason = 'failed', str(exc)
        if reviewed is not None:
            if index not in reviewed:
                continue
            if row.status != 'pending' or row.fingerprint() != reviewed[index]:
                raise ValueError('压缩包或解压位置已改变，请重新预览')
        rows.append((row, info, folder))
    if reviewed is not None and len(reviewed) != len(rows):
        raise ValueError('所选条目已变化，请重新预览')
    return rows


def _stage_entries(handler, zip_format, jobs, stage, password):
    selected = []
    for row, member, folder in iter_progress(jobs, '正在验证并解压'):
        target = stage / row.source
        check_child(stage, target)
        if folder:
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if zip_format:
            pwd = password.encode('utf-8') if password else None
            if member.flag_bits & 1 and not pwd:
                raise ValueError('压缩包包含加密文件，请填写密码')
            with handler.open(member, 'r', pwd=pwd) as source, target.open('xb') as destination:
                while True:
                    checkpoint()
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    destination.write(chunk)
        else:
            selected.append(member.filename)
    if selected:
        handler.extract(path=stage, targets=selected)
    for row, _member, folder in jobs:
        checkpoint()
        if not folder and checked_source(stage, stage / row.source).st_size != row.size:
            raise ValueError(f'解压文件大小与压缩包记录不一致：{row.source}')


def extraction_directory(options, archive=None):
    archive = archive or ensure_file_path(options.get('archiveFile')).absolute()
    return Path(options.get('targetDir') or archive.parent / 'extract').expanduser().absolute()


def unpack_files(options, py7zr):
    archive = ensure_file_path(options.get('archiveFile')).absolute()
    output = extraction_directory(options, archive)
    check_user_directory(output)
    destination = output.resolve()
    if output.exists() and not output.is_dir():
        raise ValueError('解压目标不是目录')
    password = options.get('password') or None
    version = file_version(archive.stat())
    suffix = archive.suffix.lower()
    if suffix == '.zip':
        handler = zipfile.ZipFile(archive, 'r')
    elif suffix == '.7z':
        if py7zr is None:
            raise ImportError('缺少 py7zr 依赖，无法读取 7Z')
        handler = py7zr.SevenZipFile(archive, 'r', password=password)
    else:
        raise ValueError('当前仅支持解压 ZIP / 7Z')
    files, folders, assets = [], [], []
    with handler:
        rows = _unpack_plan(handler, suffix == '.zip', output, archive, version, options)
        if options.get('dryRun'):
            return api_success('压缩包清单已读取', dryRun=True, outputDir=str(output),
                               previewRows=[row.record(True) for row, _info, _folder in rows])
        # Member names are unique within this archive. Keep these relative
        # identities separate from both the archive path and published files.
        record_inputs(row.source for row, _member, _folder in rows)
        for row, _member, _folder in rows:
            if row.status != 'pending':
                checkpoint()
                record_item(row.source, row.status, row.reason)
        jobs = [job for job in rows if job[0].status == 'pending']
        if jobs:
            if output.resolve() != destination:
                raise ValueError('解压位置已改变，请重新预览')
            output.mkdir(parents=True, exist_ok=True)
            required = sum(row.size for row, _info, _folder in jobs)
            if required > shutil.disk_usage(output).free:
                raise ValueError(f'目标磁盘剩余空间不足，所选内容共 {format_bytes(required)}')
            with operation_directory(prefix='.ppx-extract-', dir=output) as staging:
                stage = Path(staging)
                _stage_entries(handler, suffix == '.zip', jobs, stage, password)
                if file_version(archive.stat()) != version:
                    raise ValueError('压缩包在读取时发生变化，未提交解压结果')
                for row, _member, folder in iter_progress(jobs, '正在提交解压结果'):
                    try:
                        check_child(output, row.target.parent, resolved_root=destination)
                        if folder:
                            row.target.mkdir(parents=True, exist_ok=False)
                            folders.append(str(row.target))
                            publish_output(row.target)
                        else:
                            with atomic_output(row.target, allow_empty=True) as (temporary, final):
                                if final != row.target:
                                    raise FileExistsError('同名文件刚被创建，已保留现有文件')
                                os.replace(stage / row.source, temporary)
                            files.append(str(final))
                        row.status = 'done'
                    except TaskCancelled:
                        raise
                    except (ValueError, OSError) as exc:
                        row.status, row.reason = 'failed', str(exc)
                        record_item(row.source, 'failed', row.reason)
                    else:
                        asset = output_asset(row.target)
                        assets.append(asset)
                        record_item(row.source, 'success', row.reason, outputs=[asset])
    skipped = sum(row.status == 'skipped' for row, _info, _folder in rows)
    failures = [{'input': str(row.source), 'error': row.reason} for row, _info, _folder in rows if row.status == 'failed']
    completed = len(files) + len(folders)
    return api_success(
        f'解压完成，成功 {completed} 项，跳过 {skipped} 项，失败 {len(failures)} 项',
        outputDir=str(output), files=files, folders=folders, skipped=skipped, failures=failures,
        previewRows=[row.record() for row, _info, _folder in rows],
        outputAssets=assets, partial=bool(completed and failures),
        code=0 if completed or not failures else -1,
    )
