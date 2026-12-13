#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
文件管理相关 API
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import time
import uuid
from collections import Counter
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from typing import Dict

from api.core.context import TaskCancelled, checkpoint, iter_progress, publish_output, record_item
from api.core.file_archives import pack_files, unpack_files
from api.core.file_batch import (
    BatchVersions,
    FilePlan,
    check_child,
    checked_copy,
    checked_source,
    file_version,
    published_version,
)
from api.core.file_duplicates import export_duplicate_report, scan_duplicates
from api.core.file_history import MappingJournal, edit_history, inventory_lock, list_history, mapping_completed
from api.core.file_rename import rename_rule, validate_leaf
from api.core.file_search import (
    check_user_directory,
    internal_directory,
    is_link,
    normalize_extensions,
    parse_file_filters,
    search_files,
)
from api.core.journal import save_manifest
from api.core.outputs import output_asset

try:
    import py7zr
except ImportError:  # pragma: no cover
    py7zr = None

from api.utils import (
    api_error,
    api_success,
    clamp_int,
    ensure_directory,
    format_bytes,
)


def _file_failure(row, error):
    if not isinstance(error, OSError) or error.errno != errno.ENOSPC:
        return str(error)
    message = f'磁盘空间不足，当前文件大小为 {format_bytes(row.size)}'
    if row.target is None:
        return message
    try:
        free = shutil.disk_usage(row.target.parent).free
    except OSError:
        return message
    return f'{message}，目标磁盘当前可用 {format_bytes(free)}'


class FileTool:
    """文件工具"""

    def _validate(self, options: Dict | None) -> Dict:
        if options is None:
            return {}
        if not isinstance(options, dict):
            raise ValueError('参数格式错误')
        return options

    @staticmethod
    def _hash_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
        hasher = hashlib.sha256()
        with path.open('rb') as handler:
            for chunk in iter(lambda: handler.read(chunk_size), b''):
                checkpoint()
                hasher.update(chunk)
        return hasher.hexdigest()

    def _apply_file_plan(self, plan, history=''):
        """Use the exact same approved destinations and conflict decisions as preview."""
        transaction_id = f'{int(time.time())}-{uuid.uuid4().hex[:8]}' if history and not plan.dry_run else ''
        manifest_path = plan.directory / '.ppx_history' / history / f'{transaction_id}.json'
        manifest = {
            'schemaVersion': 2, 'id': transaction_id, 'directory': str(plan.directory),
            'targetDir': str(plan.target or plan.directory), 'operation': plan.action,
            'createdAt': time.time(), 'mappings': [],
        }
        if transaction_id:
            check_child(plan.directory, manifest_path)
        outputs, failures, completed, other = [], [], [], []
        skipped = []
        total_bytes = 0
        label = {'rename': '重命名', 'move': '移动', 'copy': '复制'}[plan.action]
        writing = bool(transaction_id) and any(row.status == 'pending' for row in plan.rows)
        with MappingJournal(manifest_path, manifest).writing(enabled=writing) as journal:
            for row in iter_progress(plan.rows, f'正在{label}文件'):
                record = row.record(plan.dry_run)
                published = None
                if row.status == 'pending' and not plan.dry_run:
                    try:
                        plan.verify(row)
                        if history:
                            record['signature'] = self._hash_file(row.source)
                            if plan.action == 'copy':
                                # A classification copy has a different file
                                # identity. Keep the original's identity too.
                                record['originalVersion'] = published_version(row.version)
                            journal.before(record)
                        if plan.action in {'move', 'rename'} and plan.relocate(row):
                            published = row.target
                            publish_output(published)
                        else:
                            published, _ = checked_copy(
                                row.source, row.target, lambda: plan.verify(row),
                                self._hash_file if history else None, record.get('signature'),
                            )
                            record['to'] = str(published)
                            if plan.action in {'move', 'rename'}:
                                metadata = plan.verify(row, cancellable=False)
                                plan.versions.unlink(row.source, row.version, metadata)
                        if history:
                            record['publishedVersion'] = published_version(file_version(published.lstat()))
                        record['status'] = 'done'
                        asset = output_asset(published)
                        outputs.append(asset)
                        record_item(row.source, 'success', record['reason'], outputs=[asset])
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        checkpoint()
                        record.update(status='failed', reason=_file_failure(row, exc))
                    finally:
                        if history and 'signature' in record:
                            journal.after(record)
                if record['status'] == 'failed':
                    failures.append({'input': str(row.source), 'error': record['reason']})
                    if not plan.dry_run:
                        retained = [output_asset(published)] if published else []
                        outputs.extend(retained)
                        record_item(row.source, 'failed', record['reason'], outputs=retained)
                    other.append(record)
                elif record['status'] == 'skipped':
                    skipped.append(str(row.source))
                    if not plan.dry_run:
                        record_item(row.source, 'skipped', record['reason'])
                    other.append(record)
                else:
                    completed.append(record)
                    total_bytes += row.size

        summary = {'matched': len(plan.rows), 'processed': len(completed), 'skipped': len(skipped),
                   'failed': len(failures), 'totalBytes': total_bytes, 'totalSize': format_bytes(total_bytes)}
        payload = {
            **plan.details(), 'summary': summary, 'failures': failures,
            'partial': bool(failures and completed), 'outputAssets': outputs,
            'code': 0 if plan.dry_run or completed or not failures else -1,
        }
        if history:
            payload.update(transactionId=transaction_id if manifest['mappings'] else '',
                           skipped=skipped, notApplied=other)
        if history == 'rename':
            payload['renamed'] = completed
        elif history == 'classify':
            categories = Counter(record['category'] for record in completed)
            summary.update(mode=plan.options.get('mode') or 'type', operation=plan.action)
            payload.update(operations=completed, outputDir=str(plan.target),
                           categories=[{'label': key, 'count': count} for key, count in categories.most_common()])
            label = '分类'
        else:
            for item in other:
                if item['status'] == 'skipped':
                    item['action'] = 'skip'
            payload.update(copied=0 if plan.dry_run else len(completed), skipped=len(skipped),
                           size=total_bytes, sizeText=summary['totalSize'], outputDir=str(plan.target),
                           preview=sorted(completed + other, key=lambda item: item['index']))
        message = f"{label}{'预览' if plan.dry_run else '完成'}，{'可处理' if plan.dry_run else '成功'} {len(completed)} 个，跳过 {len(skipped)} 个，失败 {len(failures)} 个"
        return api_success(message, **payload)

    def _sanitize_category_name(self, label: str) -> str:
        safe = re.sub(r'[<>:"/\\\\|?*]+', '_', (label or '').strip())
        safe = safe.strip('_') or '未分类'
        return safe[:80]

    def file_search(self, options: Dict | None = None):
        """文件搜索"""
        try:
            opts = self._validate(options)
            directory = ensure_directory(opts.get('directory'), auto_create=False)
            filters = parse_file_filters(opts)
            limit = clamp_int(opts.get('limit'), default=500, min_value=50, max_value=2000)
            if opts.get('excludeDirectory'):
                excluded = Path(opts['excludeDirectory']).expanduser().resolve()
                resolved = directory.resolve()
                if excluded == resolved or excluded in resolved.parents:
                    raise ValueError('跳过目录不能包含整个搜索目录，请单独选择输出目录')
                if excluded.exists() and not excluded.is_dir():
                    raise ValueError('跳过目录不能是文件')
                filters['exclude_directory'] = excluded
            result = search_files(directory, filters, limit)
            count = result['matchedCount']
            message = f'搜索完成，找到 {count} 个文件' if count else '未找到匹配文件'
            if result['partial']:
                reason = f'超过 {limit} 条结果上限，请缩小范围' if result['truncated'] else result['errors'][0]['message']
                message = f'搜索结果不完整，已保留 {count} 条；{reason}'
            return api_success(message, **result)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'搜索失败：{exc}')

    def file_compress(self, options: Dict | None = None):
        """列出实际归档成员，或直接生成压缩包。"""
        try:
            return pack_files(self._validate(options), py7zr)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'压缩失败：{exc}')

    def file_decompress(self, options: Dict | None = None):
        """读取压缩包清单，或按已核对的路径提取。"""
        try:
            return unpack_files(self._validate(options), py7zr)
        except TaskCancelled:
            raise
        except Exception as exc:
            if 'password' in str(exc).lower() or type(exc).__name__ == 'PasswordRequired':
                return api_error('压缩包需要密码或密码不正确，请核对后重试')
            return api_error(f'解压失败：{exc}')

    def file_batch_copy(self, options: Dict | None = None):
        """批量复制，保留目录结构，预览不创建目标目录。"""
        try:
            opts = self._validate(options)
            source = ensure_directory(opts.get('sourceDir') or opts.get('directory'))
            if not opts.get('targetDir'):
                raise ValueError('请选择目标目录')
            target = Path(opts['targetDir']).expanduser()
            if source.resolve() == target.resolve():
                raise ValueError('源目录和复制目标不能相同')
            plan = FilePlan(source, opts, 'copy', target)
            # "overwrite" was historically published as a unique copy.
            policy = 'rename' if str(opts.get('conflictPolicy')).lower() in {'rename', 'overwrite'} else 'skip'
            plan.build(lambda path, _stat, _index: (target / path.relative_to(source), ''), policy=policy)
            return self._apply_file_plan(plan)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'批量复制失败：{exc}')

    def file_batch_delete(self, options: Dict | None = None):
        """仅将已核对的普通文件移入可恢复批次。"""
        locks = ExitStack()
        try:
            opts = self._validate(options)
            directory = ensure_directory(opts.get('directory'))
            plan = FilePlan(directory, opts, 'recycle')
            rows = plan.build()
            if plan.dry_run:
                available = [str(row.source) for row in rows if row.status == 'pending']
                return api_success('预览删除列表', preview=available, count=len(available),
                                   previewRows=[row.record(True) for row in rows], **plan.details())

            batch_id = f'{int(time.time())}-{uuid.uuid4().hex[:8]}'
            recycle_dir = directory / '.ppx_recycle' / batch_id
            check_child(directory, recycle_dir)
            locks.enter_context(inventory_lock(recycle_dir.parent))
            recycle_dir.mkdir(parents=True, exist_ok=False)
            manifest_items = []
            manifest = {'schemaVersion': 2, 'id': batch_id, 'directory': str(directory),
                        'createdAt': time.time(), 'items': manifest_items}
            manifest_path = recycle_dir / 'manifest.json'
            # A user's "manifest.json" (including a folder of that name) must
            # never replace the recovery manifest or be overwritten by it.
            roots = {row.source.relative_to(directory).parts[0].casefold() for row in rows}
            data_folder = '_manifest_files'
            while data_folder.casefold() in roots:
                data_folder += '_'

            # Persist every source/destination pair before moving the first file.
            # Recovery also checks which entries physically reached this batch.
            # Rewriting the growing JSON twice per file was quadratic.
            for row in rows:
                relative = row.source.relative_to(directory)
                if relative.parts[0].casefold() == 'manifest.json':
                    relative = Path(data_folder) / relative
                row.target = recycle_dir / relative
                # A same-volume move can change ctime, but should preserve
                # file identity, length and modification time.
                manifest_items.append({'original': str(row.source), 'recycled': str(row.target),
                                       'size': row.size, 'storedVersion': list(row.version[:4]), 'status': 'pending'})
            save_manifest(manifest_path, manifest)
            total_size, deleted = 0, 0
            failures = []
            try:
                for index, row in enumerate(iter_progress(rows, '正在移入回收目录')):
                    path, target = row.source, row.target
                    record = manifest_items[index]
                    try:
                        if row.status != 'pending':
                            raise ValueError(row.reason)
                        plan.verify(row)
                        check_child(recycle_dir, target)
                        if target.exists() or target.is_symlink():
                            raise FileExistsError(f'回收目录中已存在同名文件：{target}')
                        if not plan.relocate(row):
                            raise ValueError('源文件和回收目录不在同一磁盘，请在源磁盘单独回收')
                        record['status'] = 'done'
                        deleted += 1
                        total_size += row.size
                        publish_output(target)
                        record_item(path, 'success', outputs=[output_asset(target)])
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        checkpoint()
                        if record['status'] == 'pending':
                            record['status'] = 'failed'
                        reason = _file_failure(row, exc)
                        failures.append({'input': str(path), 'error': reason})
                        record_item(path, 'failed', reason)
            finally:
                manifest['items'] = [item for item in manifest_items if item['status'] == 'done']
                save_manifest(manifest_path, manifest)
                self._close_recycle_batch(recycle_dir, manifest['items'], (row.target for row in rows))
            return api_success(
                f'已移入回收目录 {deleted} 个，失败 {len(failures)} 个',
                code=0 if deleted or not failures else -1, id=batch_id, deleted=deleted,
                size=total_size, sizeText=format_bytes(total_size), recycleDir=str(recycle_dir),
                failures=failures, partial=bool(failures and deleted), **plan.details(),
            )
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'批量删除失败：{exc}')
        finally:
            locks.close()

    def file_batch_rename(self, options: Dict | None = None):
        """按稳定路径顺序规划名称，保留选择前的原始序号。"""
        try:
            opts = self._validate(options)
            directory = ensure_directory(opts.get('directory'))
            plan = FilePlan(directory, opts, 'rename')
            plan.build(rename_rule(opts, plan.moment))
            return self._apply_file_plan(plan, 'rename')
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'批量改名失败：{exc}')

    @staticmethod
    def _safe_child(root: Path, candidate: Path) -> Path:
        resolved_root = root.resolve()
        resolved = candidate.resolve()
        try:
            resolved.relative_to(resolved_root)
        except ValueError as exc:
            raise ValueError('目标路径超出允许范围') from exc
        return resolved

    @classmethod
    def _recorded_file(cls, root, raw):
        """Keep requested leaf spelling (needed for a case-only undo)."""
        candidate = Path(raw or '')
        if not candidate.name or candidate.name in {'.', '..'}:
            raise ValueError('操作记录缺少文件名')
        if candidate.is_relative_to(root):
            check_child(root, candidate.parent)
        path = cls._safe_child(root, candidate.parent) / candidate.name
        if path.is_symlink() or (path.exists() and is_link(path.lstat())):
            raise ValueError(f'记录路径已改为链接：{path}')
        return path

    def _load_recycle_manifest(self, directory: Path, batch_dir: Path) -> Dict:
        recycle_root = directory / '.ppx_recycle'
        check_child(directory, recycle_root)
        safe_batch = self._safe_child(recycle_root, batch_dir)
        if safe_batch.parent != recycle_root.resolve() or is_link(batch_dir.lstat()):
            raise ValueError('回收批次路径无效')
        manifest_path = safe_batch / 'manifest.json'
        check_child(safe_batch, manifest_path)
        if manifest_path.is_file():
            payload = json.loads(manifest_path.read_text(encoding='utf-8'))
            if not isinstance(payload, dict) or not isinstance(payload.get('items'), list):
                raise ValueError('回收记录格式无效')
            return payload
        # Older releases stored the original tree without a batch manifest.
        items = []
        for parent, folders, names in os.walk(safe_batch, followlinks=False):
            checkpoint()
            current = Path(parent)
            folders[:] = [name for name in folders if not is_link((current / name).lstat())]
            for name in names:
                path = current / name
                if path == manifest_path or is_link(path.lstat()):
                    continue
                metadata = checked_source(safe_batch, path)
                relative = path.relative_to(safe_batch)
                items.append({'original': str(directory / relative), 'recycled': str(path), 'size': metadata.st_size})
        return {
            'schemaVersion': 1, 'id': safe_batch.name, 'directory': str(directory),
            'createdAt': safe_batch.stat().st_mtime, 'items': items,
        }

    def _recycle_records(self, directory, batch_dir, manifest, *, versions=None):
        """Only count recoverable files, including interrupted moves that actually finished."""
        entries = {}
        for item in manifest['items']:
            checkpoint()
            source = self._recorded_file(batch_dir, item.get('recycled'))
            if source == batch_dir / 'manifest.json' or source in entries:
                raise ValueError('回收记录包含重复路径或指向操作清单')
            if not source.exists():
                continue
            metadata = checked_source(batch_dir, source)
            version = file_version(metadata)
            changed = 'storedVersion' in item and item['storedVersion'] != list(version[:4])
            if versions is not None and not changed:
                versions[source] = version
            target = self._recorded_file(directory, item.get('original'))
            relative = target.relative_to(directory)
            if any(internal_directory(part) for part in relative.parent.parts):
                raise ValueError('恢复位置不能是回收、历史或任务临时目录')
            entries[source] = {**item, 'original': str(target), 'size': metadata.st_size, 'changed': changed}
        return entries

    @staticmethod
    def _close_recycle_batch(batch_dir, remaining, processed):
        # Only remove parents of known files. Leave unrelated files, empty
        # folders and their manifest untouched, even after a complete restore.
        parents = set()
        for path in processed:
            for parent in path.parents:
                if parent == batch_dir or not parent.is_relative_to(batch_dir):
                    break
                parents.add(parent)
        for parent in sorted(parents, key=lambda path: len(path.parts), reverse=True):
            try:
                check_child(batch_dir, parent)
                parent.rmdir()
            except (OSError, ValueError):
                pass
        if remaining:
            return
        manifest_path = batch_dir / 'manifest.json'
        if any(path != manifest_path for path in batch_dir.iterdir()):
            return
        manifest_path.unlink(missing_ok=True)
        batch_dir.rmdir()

    def file_recycle_list(self, options: Dict | None = None):
        """列出指定目录内由 PPX 创建的可恢复删除批次。"""
        try:
            opts = self._validate(options)
            directory = ensure_directory(opts.get('directory')).resolve()
            check_user_directory(directory)
            recycle_root = directory / '.ppx_recycle'
            check_child(directory, recycle_root)
            if not recycle_root.is_dir():
                return api_success('回收站为空', batches=[])
            batches, errors = [], []
            for batch in sorted((path for path in recycle_root.iterdir() if path.is_dir()), reverse=True):
                try:
                    manifest = self._load_recycle_manifest(directory, batch)
                    items = list(self._recycle_records(directory, batch, manifest).values())
                    total_size = sum(item['size'] for item in items)
                    batches.append({
                        'id': batch.name, 'recycleDir': str(batch),
                        'createdAt': float(manifest.get('createdAt') or batch.stat().st_mtime),
                        'count': len(items), 'size': total_size, 'sizeText': format_bytes(total_size),
                        'changedCount': sum(item['changed'] for item in items),
                        'files': [item['original'] for item in items[:100]],
                    })
                except (OSError, ValueError, TypeError, AttributeError) as exc:
                    errors.append({'id': batch.name, 'error': str(exc)})
            return api_success('回收站读取完成', batches=batches, errors=errors)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'读取回收站失败：{exc}')

    def file_recycle_restore(self, options: Dict | None = None):
        """恢复整个批次，或只恢复用户在预览中勾选的文件。"""
        locks = ExitStack()
        try:
            opts = self._validate(options)
            directory = ensure_directory(opts.get('directory')).resolve()
            check_user_directory(directory)
            batch_id = str(opts.get('id') or '').strip()
            if not batch_id or Path(batch_id).name != batch_id or batch_id in {'.', '..'}:
                raise ValueError('回收批次编号无效')
            batch = directory / '.ppx_recycle' / batch_id
            if not batch.is_dir():
                raise FileNotFoundError('回收批次不存在')
            check_child(directory, batch)
            if not opts.get('dryRun'):
                locks.enter_context(inventory_lock(batch.parent))
            manifest = self._load_recycle_manifest(directory, batch)
            entries = self._recycle_records(directory, batch, manifest)
            policy = 'skip' if opts.get('conflictPolicy') == 'skip' else 'rename'
            plan = FilePlan(batch, opts, 'restore', directory)
            plan.build(lambda path, _stat, _index: (Path(entries[path]['original']), ''),
                       policy=policy, sources=entries)
            for row in plan.rows:
                entry = entries[row.source]
                if 'storedVersion' in entry:
                    entry['changed'] = entry['storedVersion'] != list(row.version[:4])
                if row.status == 'pending' and entry['changed']:
                    row.reason = '回收后文件已变化，将恢复当前内容' + ('，' + row.reason if row.reason else '')
                    if not plan.dry_run and plan.review is None:
                        row.status, row.reason = 'skipped', '回收后文件已变化，请先预览再恢复'
            if plan.dry_run:
                preview = [{**row.record(True), 'changed': entries[row.source]['changed']} for row in plan.rows]
                return api_success('恢复预览', previewRows=preview, **plan.details())

            restored, skipped, failures = [], [], []
            manifest_path = batch / 'manifest.json'
            for row in plan.rows:
                if row.status == 'pending':
                    entries[row.source]['restoreTarget'] = str(row.target)
            manifest['items'] = list(entries.values())
            save_manifest(manifest_path, manifest)
            try:
                for row in iter_progress(plan.rows, '正在恢复文件'):
                    if row.status == 'skipped':
                        skipped.append(str(row.target))
                        record_item(row.source, 'skipped', row.reason)
                        continue
                    final = None
                    try:
                        if row.status == 'failed':
                            raise ValueError(row.reason)
                        if plan.relocate(row):
                            final = row.target
                            publish_output(final)
                        else:
                            # Legacy batches can contain a file copied across a
                            # mount point. Verify the copy before removing it.
                            signature = self._hash_file(row.source)
                            final, _ = checked_copy(row.source, row.target, lambda: plan.verify(row),
                                                    self._hash_file, signature)
                            metadata = plan.verify(row, cancellable=False)
                            plan.versions.unlink(row.source, row.version, metadata)
                        del entries[row.source]
                        row.status = 'done'
                        restored.append({'from': str(row.source), 'to': str(final)})
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        row.status, row.reason = 'failed', _file_failure(row, exc)
                        failures.append({'input': str(row.source), 'error': row.reason})
                        record_item(row.source, 'failed', row.reason, outputs=[output_asset(final)] if final else [])
                    else:
                        record_item(row.source, 'success', outputs=[output_asset(final)])
            finally:
                manifest['items'] = list(entries.values())
                save_manifest(manifest_path, manifest)
                self._close_recycle_batch(batch, entries, (Path(item['from']) for item in restored))
            return api_success(
                f'恢复 {len(restored)} 个，跳过 {len(skipped)} 个，失败 {len(failures)} 个',
                restored=restored, skipped=skipped, restoredCount=len(restored), failures=failures,
                previewRows=[row.record() for row in plan.rows], remaining=len(entries),
                partial=bool(failures and restored), code=0 if restored or not failures else -1,
            )
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'恢复失败：{exc}')
        finally:
            locks.close()

    def file_recycle_purge(self, options: Dict | None = None):
        """永久清理已核对的单个批次，或早于指定时间的批次。"""
        locks = ExitStack()
        try:
            opts = self._validate(options)
            directory = ensure_directory(opts.get('directory')).resolve()
            check_user_directory(directory)
            recycle_root = directory / '.ppx_recycle'
            check_child(directory, recycle_root)
            batch_id = str(opts.get('id') or '').strip()
            older_days = int(opts.get('olderThanDays') or 0)
            if not batch_id and older_days < 1:
                raise ValueError('请选择回收批次或指定至少一天的保留期')
            if batch_id and (Path(batch_id).name != batch_id or batch_id in {'.', '..'}):
                raise ValueError('回收批次编号无效')
            if not recycle_root.is_dir():
                return api_success('回收站为空', purged=0, count=0, dryRun=bool(opts.get('dryRun')))
            if not opts.get('dryRun'):
                locks.enter_context(inventory_lock(recycle_root))
            threshold = time.time() - older_days * 86400
            candidates = {}
            digest = hashlib.sha256()
            total = 0
            size = 0
            protected = 0
            for batch in sorted(recycle_root.iterdir()):
                checkpoint()
                if not batch.is_dir() or (batch_id and batch.name != batch_id):
                    continue
                manifest = self._load_recycle_manifest(directory, batch)
                if not batch_id and float(manifest.get('createdAt') or batch.stat().st_mtime) > threshold:
                    continue
                if not batch_id and manifest.get('schemaVersion') == 1:
                    # Legacy trees have no managed inventory. Only a specific
                    # batch selection can authorize removing their contents.
                    continue
                versions = {}
                entries = self._recycle_records(directory, batch, manifest, versions=versions)
                retained = [item for item in entries.values() if item['changed']]
                protected += len(retained)
                if retained and not versions:
                    continue
                # Preserve the exact JSON spelling used by historical previews
                # without duplicating every path in one large serialized string.
                digest.update(('[' + json.dumps(str(batch)) + ', [').encode('ascii'))
                for offset, path in enumerate(sorted(versions)):
                    checkpoint()
                    if offset:
                        digest.update(b', ')
                    digest.update(json.dumps([str(path), versions[path]]).encode('ascii'))
                digest.update(b']]')
                candidates[batch] = versions, {**manifest, 'items': retained}
                total += len(versions)
                size += sum(version[2] for version in versions.values())
            if opts.get('dryRun'):
                return api_success('清理预览', dryRun=True, count=len(candidates), fileCount=total,
                                   protectedCount=protected, sizeText=format_bytes(size), fingerprint=digest.hexdigest())
            if 'fingerprint' in opts and opts['fingerprint'] != digest.hexdigest():
                raise ValueError('回收批次已变化，请重新确认清理范围')
            changes = BatchVersions()
            for batch, (versions, retained) in iter_progress(candidates.items(), '正在清理回收批次'):
                check_child(directory, batch)
                for path, version in versions.items():
                    checkpoint()
                    metadata = checked_source(batch, path)
                    if not changes.matches(version, metadata):
                        raise ValueError('回收文件已变化，已停止清理')
                    changes.unlink(path, version, metadata)
                if retained['items']:
                    save_manifest(batch / 'manifest.json', retained)
                self._close_recycle_batch(batch, retained['items'], versions)
            message = f'已清理 {total} 份文件'
            if protected:
                message += f'，保留 {protected} 份回收后有变化的文件'
            return api_success(message, purged=len(candidates), fileCount=total, protectedCount=protected)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'清理回收站失败：{exc}')
        finally:
            locks.close()

    def file_history_list(self, options: Dict | None = None):
        """List recent undoable batches, including completed work after a crash."""
        try:
            opts = self._validate(options)
            kind = str(opts.get('kind') or '')
            if kind == 'image-rename':
                from pyapp.config.config import Config
                directory = Path(Config.appDataDir)
                root = directory / kind
            elif kind in {'rename', 'classify'}:
                directory = ensure_directory(opts.get('directory')).resolve()
                root = directory / '.ppx_history' / kind
            else:
                raise ValueError('请选择重命名、分类或图片重命名历史')
            check_child(directory, root)
            limit = clamp_int(opts.get('limit'), default=20, min_value=1, max_value=100)
            records, errors = list_history(root, kind, limit)
            return api_success('读取处理历史完成', records=records, errors=errors)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'读取处理历史失败：{exc}')

    def _verified_undo_original(self, directory, target, signature, expected):
        """Verify the original before removing a copy or recognizing a prior undo."""
        try:
            version = file_version(checked_source(directory, target))
        except FileNotFoundError as exc:
            raise ValueError('原位置缺少文件，请对照记录核对两处路径') from exc
        if expected is not None and (not version[1] or published_version(version) != expected):
            raise ValueError('原位置的文件标识或版本不符，请核对两处路径')
        if (not signature or self._hash_file(target) != signature
                or file_version(checked_source(directory, target)) != version):
            raise ValueError('原位置文件的内容或版本发生变化，请核对两处路径')
        return version

    def _undo_file_plan(self, opts, history):
        directory = ensure_directory(opts.get('directory')).resolve()
        transaction_id = str(opts.get('transactionId') or opts.get('id') or '').strip()
        title = '重命名' if history == 'rename' else '分类'
        if not transaction_id or Path(transaction_id).name != transaction_id:
            raise ValueError(f'{title}事务编号无效')
        manifest_path = directory / '.ppx_history' / history / f'{transaction_id}.json'
        check_child(directory, manifest_path)
        if not manifest_path.is_file():
            raise FileNotFoundError(f'{title}事务不存在或已撤销')
        with edit_history(manifest_path, retire_rename=history == 'rename') as manifest:
            action = 'rename' if history == 'rename' else manifest.get('operation')
            if action not in {'copy', 'move', 'rename'}:
                raise ValueError('原操作记录无效，无法撤销')
            target_root = directory if history == 'rename' else ensure_directory(manifest['targetDir']).resolve()
            restored, removed, skipped = [], [], []
            verified_count = 0
            changes = BatchVersions()
            for record in iter_progress(list(reversed(manifest.get('mappings') or [])), f'正在撤销{title}'):
                if record.get('status') == 'undone':
                    continue
                try:
                    if not mapping_completed(record):
                        raise ValueError('原任务未完整结束，请手动核对')
                    source = self._recorded_file(target_root, record.get('to'))
                    target = self._recorded_file(directory, record.get('from'))
                    signature = record.get('signature')
                    try:
                        version = file_version(checked_source(target_root, source))
                    except FileNotFoundError:
                        # A crash can leave a completed undo without a receipt.
                        # Mere occupancy of the original path proves nothing.
                        expected = record.get('originalVersion' if action == 'copy' else 'publishedVersion')
                        if not expected:
                            raise ValueError('处理后的文件缺失，旧记录无法核实原件身份，请手动核对两处路径') from None
                        self._verified_undo_original(directory, target, signature, expected)
                        try:
                            source.lstat()
                        except FileNotFoundError:
                            pass
                        else:
                            raise ValueError('核对期间处理后的位置重新出现文件，请手动核对')
                        record['status'] = 'undone'
                        record['undoVerifiedAt'] = time.time()
                        verified_count += 1
                        record_item(source, 'skipped', '已核实原位置文件，无需重复撤销')
                        continue
                    if action == 'copy' and not record.get('publishedVersion'):
                        raise ValueError('旧批次无法确认副本身份，已保留。请核对原路径和分类路径后手动移除副本')
                    if action == 'copy' and not version[1]:
                        raise ValueError('当前磁盘未提供可靠的副本文件标识，已保留。请核对两处路径后手动处理')
                    if 'publishedVersion' in record and published_version(version) != record['publishedVersion']:
                        raise ValueError('处理后的文件已被替换或修改，保留现有文件')
                    if not signature or self._hash_file(source) != signature:
                        raise ValueError('处理后的文件已修改，保留现有文件')

                    def verify(*, cancellable=True):
                        if cancellable:
                            checkpoint()
                        metadata = checked_source(target_root, source)
                        if file_version(metadata) != version:
                            raise ValueError('撤销期间文件已变化，已停止处理该项')
                        check_child(directory, target.parent)
                        return metadata

                    restored_path = None
                    if action == 'copy':
                        # Do not remove a classification copy if it has become the
                        # last intact version of the original.
                        original_version = self._verified_undo_original(
                            directory, target, signature, record.get('originalVersion'))
                        if source.samefile(target):
                            raise ValueError('分类副本与原件指向同一文件，已保留')
                        metadata = verify()
                        if file_version(checked_source(directory, target)) != original_version:
                            raise ValueError('原文件已修改，保留分类副本')
                        changes.unlink(source, version, metadata)
                        removed.append({'from': str(source), 'to': str(target)})
                    else:
                        if changes.relocate(source, target, version, verify):
                            publish_output(target)
                            restored_path = target
                        else:
                            restored_path, _ = checked_copy(source, target, verify, self._hash_file, signature)
                            changes.unlink(source, version, verify(cancellable=False))
                        restored.append({'from': str(source), 'to': str(restored_path)})
                    record['status'] = 'undone'
                    record_item(source, 'success', outputs=[output_asset(restored_path)] if restored_path else [])
                except TaskCancelled:
                    raise
                except (OSError, ValueError) as exc:
                    skipped.append({'from': record.get('to'), 'to': record.get('from'), 'reason': str(exc)})
                    record_item(record.get('to', ''), 'skipped', str(exc))
        undone_count = len(restored) + len(removed)
        message = f'{title}撤销完成，成功撤销 {undone_count} 项' if undone_count else f'{title}核对完成'
        if verified_count:
            message += f'，{verified_count} 项已核实在原位置，无需重复撤销'
        if skipped:
            message += f'，保留 {len(skipped)} 项，请查看明细'
        if not (undone_count or verified_count or skipped):
            message += '，没有需要撤销的项目'
        return api_success(message, restored=restored, removed=removed, skipped=skipped,
                           restoredCount=undone_count, undoneCount=undone_count, removedCount=len(removed),
                           alreadyRestoredCount=verified_count,
                           outputAssets=[output_asset(item['to']) for item in restored])

    def file_batch_rename_undo(self, options: Dict | None = None):
        """根据事务清单撤销一次批量重命名。"""
        try:
            return self._undo_file_plan(self._validate(options), 'rename')
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'撤销重命名失败：{exc}')

    def file_classify_undo(self, options: Dict | None = None):
        """撤销分类时保留之后修改过的文件。"""
        try:
            return self._undo_file_plan(self._validate(options), 'classify')
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'分类撤销失败：{exc}')

    def file_deduplicate(self, options: Dict | None = None):
        """只读重复候选审查；来源文件从不自动删除。"""
        try:
            opts = self._validate(options)
            directory = ensure_directory(opts.get('directory'), auto_create=False)
            mode = str(opts.get('mode', 'content')).lower()
            filters = parse_file_filters(opts)
            if opts.get('excludeDirectory'):
                excluded = Path(opts['excludeDirectory']).expanduser().resolve()
                resolved = directory.resolve()
                if excluded == resolved or excluded in resolved.parents or (excluded.exists() and not excluded.is_dir()):
                    raise ValueError('跳过目录必须是独立目录，不能覆盖整个扫描范围')
                filters['exclude_directory'] = excluded
            limit = clamp_int(opts.get('limit'), default=5000, min_value=100, max_value=20000)
            result = scan_duplicates(directory, filters, limit, mode)
            message = '扫描完整' if result['complete'] else '扫描不完整，请缩小范围或处理读取错误后重试'
            return api_success(f"{message}，找到 {result['totalGroups']} 组{'同名候选' if mode == 'name' else '相同内容'}", **result)
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'文件去重失败：{exc}')

    def file_deduplicate_report(self, options: Dict | None = None):
        """将已检查的扫描快照导出为可继续处理的 Excel 报告。"""
        try:
            opts = self._validate(options)
            output_dir = ensure_directory(opts.get('outputDir'), auto_create=True)
            target = export_duplicate_report(opts.get('groups'), opts.get('summary'), output_dir)
            return api_success('已导出扫描时快照，来源文件保持不变', file=str(target), outputDir=str(output_dir))
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'导出核对报告失败：{exc}')

    @staticmethod
    def _category_rules(raw, *, by_type):
        # Workflow editors store text, old presets may already contain objects.
        if isinstance(raw, str):
            raw = raw.strip()
            if not raw:
                return []
            if by_type and not raw.startswith('['):
                rules = []
                for line_no, line in enumerate(raw.splitlines(), 1):
                    if not line.strip():
                        continue
                    label, separator, extensions = line.partition('=')
                    if not separator or not label.strip() or not extensions.strip():
                        raise ValueError(f'第 {line_no} 行规则无效，请填写「分类名 = 扩展名,扩展名」')
                    rules.append({'label': label.strip(), 'extensions': extensions})
                return rules
            try:
                raw = json.loads(raw)
            except ValueError as exc:
                raise ValueError('分类规则不是有效的 JSON 数组') from exc
        if not isinstance(raw, list) or not all(isinstance(rule, dict) for rule in raw):
            raise ValueError('请提供分类规则列表')
        return raw

    def file_auto_classify(self, options: Dict | None = None):
        """按类型/大小/日期分类整理"""
        try:
            opts = self._validate(options)
            directory = ensure_directory(opts.get('directory') or opts.get('sourceDir'), auto_create=False)
            target_dir = Path(opts['targetDir']).expanduser() if opts.get('targetDir') else directory / '_classified'
            mode = str(opts.get('mode', 'type')).lower()
            if mode not in {'type', 'size', 'date'}:
                mode = 'type'
            operation = str(opts.get('operation', 'copy')).lower()
            if operation not in {'copy', 'move'}:
                operation = 'copy'
            conflict_policy = str(opts.get('conflictPolicy', 'rename')).lower()
            plan = FilePlan(directory, opts, operation, target_dir)

            type_map = []
            raw_rules = self._category_rules(opts.get('typeMap') or [], by_type=True) if mode == 'type' else []
            for index, entry in enumerate(raw_rules, 1):
                label = str(entry.get('label') or entry.get('name') or '').strip()
                normalized = normalize_extensions(entry.get('extensions') or entry.get('exts') or [])
                if not label or not normalized:
                    raise ValueError(f'第 {index} 条分类规则缺少名称或扩展名')
                type_map.append((label, normalized))
            if not type_map:
                type_map = [
                    ('图片', ['png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'tiff']),
                    ('视频', ['mp4', 'mov', 'avi', 'mkv', 'webm']),
                    ('音频', ['mp3', 'wav', 'flac', 'aac', 'ogg']),
                    ('文档', ['pdf', 'doc', 'docx', 'ppt', 'pptx', 'xls', 'xlsx', 'txt']),
                    ('压缩包', ['zip', '7z', 'rar', 'gz']),
                ]

            raw_buckets = self._category_rules(opts.get('sizeBuckets') or [], by_type=False) if mode == 'size' else []
            if not raw_buckets:
                raw_buckets = [
                    {'label': '小于1MB', 'maxMB': 1},
                    {'label': '1-10MB', 'minMB': 1, 'maxMB': 10},
                    {'label': '10-100MB', 'minMB': 10, 'maxMB': 100},
                    {'label': '≥100MB', 'minMB': 100},
                ]
            size_buckets = []
            for bucket in raw_buckets:
                label = bucket.get('label') or '未分组'
                min_bytes = bucket.get('minBytes')
                max_bytes = bucket.get('maxBytes')
                if min_bytes is None and bucket.get('minMB') is not None:
                    min_bytes = float(bucket['minMB']) * 1024 * 1024
                if max_bytes is None and bucket.get('maxMB') is not None:
                    max_bytes = float(bucket['maxMB']) * 1024 * 1024
                min_b = int(min_bytes) if min_bytes is not None else None
                max_b = int(max_bytes) if max_bytes is not None else None
                if (min_b is not None and min_b < 0) or (max_b is not None and max_b <= (min_b or 0)):
                    raise ValueError(f'分组「{label}」的大小区间无效，请检查上下限')
                size_buckets.append({'label': label, 'min': min_b, 'max': max_b})

            date_format = opts.get('dateFormat') or '%Y-%m'
            date_field = str(opts.get('dateField', 'modified')).lower()
            fallback_label = opts.get('fallbackLabel') or '未分类'

            def resolve_category(path: Path, stat) -> str:
                if mode == 'size':
                    size = stat.st_size
                    for bucket in size_buckets:
                        min_b = bucket['min']
                        max_b = bucket['max']
                        if (min_b is None or size >= min_b) and (max_b is None or size < max_b):
                            return bucket['label']
                    return fallback_label
                if mode == 'date':
                    if date_field == 'created':
                        timestamp = getattr(stat, 'st_ctime', stat.st_mtime)
                    elif date_field == 'accessed':
                        timestamp = getattr(stat, 'st_atime', stat.st_mtime)
                    else:
                        timestamp = stat.st_mtime
                    dt = datetime.fromtimestamp(timestamp)
                    try:
                        return dt.strftime(date_format)
                    except Exception:
                        return dt.strftime('%Y-%m')
                ext = path.suffix.lower().lstrip('.')
                for label, exts in type_map:
                    if ext in exts:
                        return label
                return ext.upper() or fallback_label

            def destination(path, metadata, _position):
                label = validate_leaf(self._sanitize_category_name(resolve_category(path, metadata)))
                if internal_directory(label):
                    raise ValueError('分类名称不能使用回收、历史或任务临时目录')
                return target_dir / label / path.name, label

            plan.build(destination, policy=conflict_policy)
            return self._apply_file_plan(plan, 'classify')
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'文件分类失败：{exc}')
