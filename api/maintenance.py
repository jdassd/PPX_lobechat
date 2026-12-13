#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Backup, restore staging and privacy-safe diagnostic bundles."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import suppress
from pathlib import Path
from typing import Any, Dict

from api.core.outputs import atomic_output, write_output
from api.core.restore_access import exclusive_restore, update_restore_marker
from api.core.restore_plan import (
    RestoreRollback,
    browser_history,
    impact,
    member_path,
    paused_restore,
    pending_info,
    preference_key,
    preference_record,
    prepare_workbench,
    restore_scope,
    selected_file,
    staged_archive,
    store_json,
    web_session_path,
    web_session_summary,
)
from api.core.restore_plan import (
    restore_dir as local_restore_dir,
)
from api.utils.error_handler import api_error, api_success
from pyapp.config.config import Config

_BACKUP_MANIFEST = "PPX_BACKUP_MANIFEST.json"
_FRONTEND_STATE = "frontend_state.json"
_EXCLUDED_ROOTS = {"backups", "restore"}
_MAX_BACKUP_MEMBERS = 200_000
_MAX_BACKUP_BYTES = 100 * 1024 * 1024 * 1024
_HASH_CHUNK_SIZE = 1024 * 1024
_RESTORE_LOCK = threading.RLock()


class MaintenanceMixin:
    """Cross-platform maintenance APIs for the desktop application."""

    @staticmethod
    def _maintenance_safe_frontend_state(value: Any) -> Dict[str, str]:
        if not isinstance(value, dict):
            return {}
        output = {}
        for key, item in value.items():
            key = str(key)
            if preference_key(key) and isinstance(item, str) and len(item) <= 1_000_000:
                output[key] = item
        return output

    @staticmethod
    def _maintenance_backup_path(output_dir: str = "", marker: str = "backup") -> Path:
        directory = Path(str(output_dir)).expanduser().resolve() if output_dir else Path(Config.appDataDir) / "backups"
        directory.mkdir(parents=True, exist_ok=True)
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        target = directory / f'PPX_{marker}_{Config.appVersion.lstrip("v")}_{timestamp}.zip'
        index = 2
        while target.exists() or target.is_symlink():
            target = directory / f'PPX_{marker}_{Config.appVersion.lstrip("v")}_{timestamp}_{index}.zip'
            index += 1
        return target

    @staticmethod
    def _maintenance_is_excluded(relative: Path) -> bool:
        if not relative.parts:
            return False
        if relative.parts[0].casefold() in _EXCLUDED_ROOTS:
            return True
        return (len(relative.parts) == 2 and relative.parts[0].casefold() == 'image-rename'
                and relative.name.casefold() == '.ppx-mutation.lock')

    @classmethod
    def _maintenance_backup_files(cls, app_data, *, data, web_session):
        # Prune excluded directories before enumeration, including a live or
        # unreadable browser profile when the user only wants collected tables.
        folders = [app_data] if data or web_session else []
        while folders:
            for path in folders.pop().iterdir():
                relative = path.relative_to(app_data)
                if cls._maintenance_is_excluded(relative):
                    continue
                selected = selected_file(relative, data=data, web_session=web_session)
                if not selected and not (web_session and web_session_path(relative, include_parent=True)):
                    continue
                if path.is_symlink() or path.resolve() != path:
                    continue
                if path.is_dir():
                    folders.append(path)
                elif selected and path.is_file():
                    yield path

    @staticmethod
    def _maintenance_sha256_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(_HASH_CHUNK_SIZE), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _maintenance_sha256_archive_member(archive: zipfile.ZipFile, name: str) -> str:
        digest = hashlib.sha256()
        with archive.open(name) as handle:
            for chunk in iter(lambda: handle.read(_HASH_CHUNK_SIZE), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def maintenance_backup_create(self, options: Dict | None = None):
        try:
            options = options or {}
            app_data = Path(Config.appDataDir).resolve()
            marker = "before_restore" if options.get("_marker") == "before_restore" else "backup"
            target = self._maintenance_backup_path(str(options.get("outputDir") or ""), marker)
            frontend_state = self._maintenance_safe_frontend_state(options.get("frontendState"))
            frontend_bytes = json.dumps(frontend_state, ensure_ascii=False, indent=2).encode("utf-8")
            files = []
            total_bytes = 0
            include_data = bool(options.get('includeData', True))
            include_session = options.get('includeWebSession') is True
            if not include_data and not include_session and not frontend_state and marker != 'before_restore':
                return api_error('请至少选择一类可用的备份内容')
            with atomic_output(target) as (temp_target, final):
                excluded_outputs = {target.resolve(), temp_target.resolve()}
                with tempfile.TemporaryDirectory(prefix='ppx-backup-snapshot-') as snapshot_dir, zipfile.ZipFile(temp_target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                    for path in self._maintenance_backup_files(app_data, data=include_data, web_session=include_session):
                        relative = path.relative_to(app_data)
                        if path in excluded_outputs or path.name.endswith(('-wal', '-shm', '-journal', '.tmp')):
                            continue
                        snapshot = Path(snapshot_dir) / 'snapshot'
                        with path.open('rb') as header:
                            is_sqlite = header.read(16) == b'SQLite format 3\x00'
                        if is_sqlite:
                            snapshot.unlink(missing_ok=True)
                            source_db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=30)
                            destination_db = sqlite3.connect(snapshot)
                            try:
                                source_db.backup(destination_db)
                                if destination_db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                                    raise ValueError(f'数据库一致性检查失败：{relative}')
                            finally:
                                destination_db.close()
                                source_db.close()
                        else:
                            shutil.copyfile(path, snapshot)
                        checksum = self._maintenance_sha256_file(snapshot)
                        archive.write(snapshot, f"data/{relative.as_posix()}")
                        size = snapshot.stat().st_size
                        files.append({"path": relative.as_posix(), "size": size, "sha256": checksum, 'snapshot': 'sqlite-backup' if is_sqlite else 'file-copy'})
                        total_bytes += size
                    if not files and not frontend_state and include_session and marker != 'before_restore':
                        raise ValueError('当前没有可备份的网页会话文件，请选择其他备份内容')
                    archive.writestr(_FRONTEND_STATE, frontend_bytes)
                    manifest = {
                        "schemaVersion": 2,
                        "appVersion": Config.appVersion,
                        "createdAt": time.time(),
                        "platform": Config.appSystem,
                        "fileCount": len(files),
                        "frontendCount": len(frontend_state),
                        "webSession": web_session_summary(files),
                        "totalBytes": total_bytes,
                        "hashAlgorithm": "sha256",
                        "frontendStateSha256": hashlib.sha256(frontend_bytes).hexdigest(),
                        "files": files,
                    }
                    archive.writestr(_BACKUP_MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
                validated_manifest, _ = self._maintenance_validate_backup(temp_target)
            return api_success("备份已创建并通过完整性校验", output=str(final), manifest=validated_manifest)
        except Exception as exc:
            return api_error(f"创建备份失败：{exc}")

    @staticmethod
    def _maintenance_validate_backup(path: Path, browser_tasks=None):
        if not path.is_file() or path.suffix.lower() != ".zip":
            raise ValueError("请选择 PPX 备份 ZIP 文件")
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > _MAX_BACKUP_MEMBERS:
                raise ValueError("备份文件条目数量超过安全上限")
            if sum(max(0, info.file_size) for info in infos) > _MAX_BACKUP_BYTES:
                raise ValueError("备份展开后的体积超过安全上限")
            names = [info.filename for info in infos]
            if len(names) != len(set(map(os.path.normcase, names))):
                raise ValueError("备份包含重复文件条目")
            if _BACKUP_MANIFEST not in names:
                raise ValueError("不是有效的 PPX 备份文件")
            for info in infos:
                member_path(info.filename)
                if info.flag_bits & 0x1:
                    raise ValueError("不支持加密的备份条目")
                if info.filename == _FRONTEND_STATE and info.file_size > 32 * 1024 * 1024:
                    raise ValueError('界面偏好数据过大')
                if info.filename == _BACKUP_MANIFEST and info.file_size > 128 * 1024 * 1024:
                    raise ValueError('备份清单过大')
            manifest = json.loads(archive.read(_BACKUP_MANIFEST).decode("utf-8"))
            if not isinstance(manifest, dict):
                raise ValueError("备份清单格式无效")
            schema_version = int(manifest.get("schemaVersion") or 0)
            if schema_version not in {1, 2}:
                raise ValueError("备份版本不受支持")
            manifest_files = manifest.get("files")
            if not isinstance(manifest_files, list):
                raise ValueError("备份文件清单无效")
            expected = {}
            manifest_total = 0
            for item in manifest_files:
                if not isinstance(item, dict):
                    raise ValueError("备份文件清单无效")
                relative = member_path(item.get('path'))
                if MaintenanceMixin._maintenance_is_excluded(relative):
                    raise ValueError("备份清单包含不安全路径")
                member_name = f"data/{relative.as_posix()}"
                if member_name in expected:
                    raise ValueError("备份清单包含重复路径")
                size = int(item.get("size") or 0)
                if size < 0:
                    raise ValueError("备份清单包含无效文件大小")
                expected[member_name] = item
                manifest_total += size
            actual = {info.filename: info for info in infos if info.filename.startswith("data/") and not info.is_dir()}
            if set(actual) != set(expected):
                raise ValueError("备份内容与文件清单不一致")
            if int(manifest.get("fileCount") or 0) != len(expected) or int(manifest.get("totalBytes") or 0) != manifest_total:
                raise ValueError("备份汇总信息与文件清单不一致")
            for member_name, item in expected.items():
                if actual[member_name].file_size != int(item.get("size") or 0):
                    raise ValueError(f"备份文件大小校验失败：{item.get('path')}")
                if schema_version >= 2:
                    expected_hash = str(item.get("sha256") or "").lower()
                    if len(expected_hash) != 64:
                        raise ValueError(f"备份文件摘要缺失：{item.get('path')}")
                    actual_hash = MaintenanceMixin._maintenance_sha256_archive_member(archive, member_name)
                    if not hmac.compare_digest(actual_hash, expected_hash):
                        raise ValueError(f"备份文件完整性校验失败：{item.get('path')}")
            try:
                frontend_state = json.loads(archive.read(_FRONTEND_STATE).decode('utf-8')) if _FRONTEND_STATE in names else {}
                if not isinstance(frontend_state, dict):
                    raise ValueError('界面偏好内容格式无效')
            except (ValueError, UnicodeDecodeError):
                if schema_version >= 2:
                    raise ValueError('界面偏好内容格式无效')
                frontend_state = {}
            if schema_version >= 2:
                if _FRONTEND_STATE not in names:
                    raise ValueError("备份缺少界面状态文件")
                frontend_hash = MaintenanceMixin._maintenance_sha256_archive_member(archive, _FRONTEND_STATE)
                expected_frontend_hash = str(manifest.get("frontendStateSha256") or "").lower()
                if not hmac.compare_digest(frontend_hash, expected_frontend_hash):
                    raise ValueError("备份界面状态完整性校验失败")
            if schema_version < 2:
                corrupted = archive.testzip()
                if corrupted:
                    raise ValueError(f"备份 ZIP 校验失败：{corrupted}")
            signature = [(info.filename, info.file_size, info.CRC) for info in infos]
            receipt = hashlib.sha256(json.dumps([manifest, signature], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        history = browser_history(frontend_state, browser_tasks)
        preferences = MaintenanceMixin._maintenance_safe_frontend_state(frontend_state)
        # A completed migration means the browser may still contain deleted
        # history. Offer it separately, but use a restored task store by default.
        history['defaultRestore'] = bool(history['count'] and (
            not history['migrated'] or not any(
                entry['path'] in {'workbench.sqlite3', 'tasks/history.json', 'tasks/history.bak'}
                for entry in manifest_files
            )
        ))
        manifest = dict(manifest, revision=receipt, browserHistory=history, frontendCount=len(preferences),
                        fileCount=len(expected), totalBytes=manifest_total, webSession=web_session_summary(manifest_files))
        manifest["integrity"] = {
            "algorithm": "SHA-256" if schema_version >= 2 else "ZIP CRC",
            "verified": schema_version >= 2,
            "legacy": schema_version < 2,
        }
        return manifest, preferences

    def maintenance_backup_inspect(self, options: Dict | str | None = None):
        try:
            raw = options.get("filePath") if isinstance(options, dict) else options
            path = Path(str(raw or "")).expanduser().resolve()
            manifest, frontend_state = self._maintenance_validate_backup(path)
            plan = impact(Config.appDataDir, manifest, frontend_state)
            with_history = impact(Config.appDataDir, manifest, frontend_state, True) if manifest['browserHistory']['count'] else plan
            session_plan, session_error = None, ''
            if manifest['webSession']['included']:
                try:
                    session_plan = impact(Config.appDataDir, manifest, {}, data=False, web_session=True)
                except (OSError, ValueError, RuntimeError) as exc:
                    # An unavailable profile must not block independent records.
                    session_error = str(exc)
            return api_success("备份校验通过", manifest=manifest, frontendState=frontend_state, path=str(path),
                               impact=plan, impactWithHistory=with_history, webSessionImpact=session_plan,
                               webSessionError=session_error)
        except Exception as exc:
            return api_error(f"校验备份失败：{exc}")

    def maintenance_backup_restore(self, options: Dict | None = None):
        """Validate the staged copy, then publish the restart marker in a single step."""
        staged = None
        try:
            options = options or {}
            source = Path(str(options.get('filePath') or '')).expanduser().resolve()
            if not source.is_file() or source.suffix.lower() != '.zip':
                raise ValueError('请选择 PPX 备份 ZIP 文件')
            with _RESTORE_LOCK, update_restore_marker(Config.appDataDir) as root:
                marker_path = root / 'pending.json'
                if paused_restore(root) or marker_path.exists() or (root / 'preferences-ready.json').exists():
                    return api_error('已有待完成的恢复，请先完成或取消上次安排')
                staged = root / f'pending-{uuid.uuid4().hex}.zip'
                shutil.copy2(source, staged)
                manifest, frontend = self._maintenance_validate_backup(staged)
                if options.get('revision') and manifest['revision'] != options['revision']:
                    raise ValueError('备份内容已变更，请重新选择并核对恢复范围')
                scope = restore_scope(options, manifest, frontend)
                if not any(scope.values()):
                    raise ValueError('请至少选择一类可恢复的内容')
                if scope['restoreData'] or scope['restoreWebSession']:
                    impact(Config.appDataDir, manifest, frontend, scope['restoreBrowserTasks'],
                           data=scope['restoreData'], web_session=scope['restoreWebSession'])
                marker = {
                    'schemaVersion': 2, 'archive': str(staged), 'requestedAt': time.time(),
                    'source': str(source), 'revision': manifest['revision'], **scope,
                    'currentFrontend': (self._maintenance_safe_frontend_state(options.get('currentFrontend'))
                                        if scope['restoreFrontend'] else {}),
                }
                store_json(marker_path, marker)
                staged = None
            return api_success('恢复已安排，将在下次启动时应用', requiresRestart=True, manifest=manifest,
                               frontendState=frontend if scope['restoreFrontend'] else {})
        except Exception as exc:
            return api_error(f'安排恢复失败：{exc}')
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)

    def maintenance_restore_status(self):
        try:
            with _RESTORE_LOCK:
                return api_success('已读取恢复状态', **pending_info(Config.appDataDir))
        except Exception as exc:
            return api_error(f'无法读取恢复状态：{exc}')

    def maintenance_restore_cancel(self, options=None):
        try:
            with _RESTORE_LOCK, update_restore_marker(Config.appDataDir) as root:
                marker_path = root / 'pending.json'
                paused = paused_restore(root)
                if not paused and not marker_path.is_file():
                    return api_success('没有待恢复的备份', canceled=False)
                attempt_path = root / 'in-progress.json'
                try:
                    source = marker_path if marker_path.is_file() else attempt_path
                    if source.is_symlink() or source.resolve() != source or not source.is_file():
                        raise ValueError('恢复记录路径已改变')
                    if source == attempt_path and source.stat().st_size > 32768:
                        raise ValueError('上次恢复记录格式错误')
                    marker = json.loads(source.read_text(encoding='utf-8'))
                    archive = staged_archive(root, marker)
                except (ValueError, OSError, TypeError, AttributeError, RecursionError, RuntimeError):
                    # Invalid pointers must never be used for deletion.
                    marker, archive = {}, None
                revision = (options or {}).get('revision')
                if revision and revision != marker.get('revision'):
                    return api_error('恢复安排已变更，请先刷新状态')
                # A crash after staging preferences must not apply them on the
                # next launch after the user has canceled this restore.
                ready = root / 'preferences-ready.json'
                if paused:
                    with suppress(FileNotFoundError):
                        if ready.is_dir() and not ready.is_symlink():
                            raise ValueError('界面偏好路径被目录占用，已保留暂停状态')
                        os.replace(ready, root / f'preferences-paused-{uuid.uuid4().hex}.json')
                # Retire the guard last. A sharing violation on pending.json
                # must leave automatic replay disabled.
                marker_path.unlink(missing_ok=True)
                if paused:
                    attempt_path.unlink(missing_ok=True)
                if archive is not None:
                    with suppress(OSError):
                        archive.unlink(missing_ok=True)
                return api_success('已取消待恢复安排，原始备份保留', canceled=True)
        except Exception as exc:
            return api_error(f'取消恢复失败：{exc}')

    def maintenance_restore_preferences(self, options=None):
        """Keep the UI state available until the renderer confirms all keys were written."""
        try:
            with _RESTORE_LOCK, update_restore_marker(Config.appDataDir) as root:
                if paused_restore(root):
                    return api_error('上次恢复已暂停，请先核对文件并取消恢复安排，当前偏好未修改')
                source = root / 'preferences-ready.json'
                if not source.is_file():
                    return api_success('无待应用的界面偏好', frontendState={})
                digest, record = preference_record(source)
                discard = (options or {}).get('discardDigest')
                if discard:
                    if not isinstance(discard, str) or not hmac.compare_digest(discard, digest):
                        return api_error('待恢复的界面偏好已变更，请先刷新状态')
                    if record is None:
                        # Keep the damaged original for recovery, outside the live marker.
                        os.replace(source, source.with_name(f'preferences-damaged-{uuid.uuid4().hex}.json'))
                    else:
                        source.unlink()
                    return api_success('已停止恢复界面偏好，当前设置保留')
                if not record:
                    return api_error('待恢复的界面偏好记录损坏，可在设置与维护中选择保留当前设置')
                revision = (options or {}).get('acknowledge')
                if revision:
                    if record.get('revision') != revision:
                        return api_error('待恢复的界面偏好已变更')
                    source.unlink()
                    return api_success('界面偏好已恢复')
                return api_success('可恢复界面偏好', revision=record.get('revision'),
                                   frontendState=self._maintenance_safe_frontend_state(record.get('state')))
        except Exception as exc:
            return api_error(f'处理界面偏好失败：{exc}')

    def maintenance_apply_pending_restore(self):
        try:
            with _RESTORE_LOCK:
                root = local_restore_dir(Config.appDataDir)
                pending = root / 'pending.json'
                ready = root / 'preferences-ready.json'
                if not pending.is_file() and not ready.is_file() and not paused_restore(root):
                    return api_success('没有待应用的恢复', restored=False, preferencesReady=False)
                with exclusive_restore(root) as acquired:
                    if acquired:
                        return self._maintenance_apply_restore()
                    if not pending.is_file() and not ready.is_file() and not paused_restore(root):
                        return api_success('恢复安排已由其他窗口处理', restored=False, preferencesReady=False)
                    return api_error('其他 PPX 窗口仍在使用此数据目录。已保留恢复安排，请关闭所有 PPX 窗口后重新启动。',
                                     restored=False, deferred=True, preferencesReady=False)
        except Exception as exc:
            return api_error(f'无法安全应用待恢复备份：{exc}', restored=False)

    def _maintenance_apply_restore(self):
        attempt_path = None
        try:
            app_data = Path(Config.appDataDir).resolve()
            restore_dir = local_restore_dir(app_data)
            ready = restore_dir / 'preferences-ready.json'
            marker_path = restore_dir / 'pending.json'
            paused = paused_restore(restore_dir)
            if paused:
                return api_error(paused['pauseReason'], restored=False, preferencesReady=False, **paused)
            if not marker_path.is_file():
                return api_success('没有待应用的恢复', restored=False, preferencesReady=ready.is_file())
            # The independent guard survives both a hard exit and a locked
            # pending.json. Only a completed transaction or explicit cancellation
            # can permit another attempt with this profile.
            attempt_path = restore_dir / 'in-progress.json'
            attempt = {'schemaVersion': 1, 'startedAt': time.time(), 'phase': 'preparing'}
            store_json(attempt_path, attempt)
            if ready.exists():
                raise ValueError('仍有上次恢复的界面偏好未处理')
            marker = json.loads(marker_path.read_text(encoding='utf-8'))
            archive_path = staged_archive(restore_dir, marker)
            browser_tasks = []
            manifest, frontend = self._maintenance_validate_backup(archive_path, browser_tasks)
            if marker.get('revision') and manifest['revision'] != marker['revision']:
                raise ValueError('待恢复的备份内容已变更，请取消后重新选择备份')
            scope = restore_scope(marker, manifest, frontend)
            if not any(scope.values()):
                raise ValueError('未选择可恢复的内容。网页会话需单独勾选，请取消安排后重新选择备份')
            restore_data = scope['restoreData']
            restore_frontend = scope['restoreFrontend']
            restore_session = scope['restoreWebSession']
            if not scope['restoreBrowserTasks']:
                browser_tasks = []
            if restore_data or restore_session:
                impact(app_data, manifest, frontend, bool(browser_tasks), data=restore_data, web_session=restore_session)
            with tempfile.TemporaryDirectory(prefix="ppx-restore-", dir=str(restore_dir), ignore_cleanup_errors=True) as temp_dir:
                staging = Path(temp_dir)
                with zipfile.ZipFile(archive_path) as archive:
                    for info in archive.infolist():
                        if not info.filename.startswith('data/') or info.is_dir():
                            continue
                        relative = member_path(info.filename).relative_to('data')
                        if relative.is_absolute() or ".." in relative.parts or self._maintenance_is_excluded(relative):
                            continue
                        if not selected_file(relative, data=restore_data, web_session=restore_session):
                            continue
                        staged = staging / relative
                        try:
                            # Use the actual restore volume's rules for case and
                            # Unicode aliases. Never merge two files by truncation.
                            staged.parent.mkdir(parents=True, exist_ok=True)
                            with archive.open(info) as source_handle, staged.open('xb') as target_handle:
                                shutil.copyfileobj(source_handle, target_handle)
                        except (FileExistsError, IsADirectoryError, NotADirectoryError) as exc:
                            raise ValueError(
                                f'备份中的路径在本机磁盘上重名或与目录冲突：{relative}。'
                                '尚未替换本机数据，请核对文件名后重新生成备份'
                            ) from exc
                import_info = prepare_workbench(staging, app_data, browser_tasks)
                # Validate the staged files before creating the safety backup.
                backup_result = self.maintenance_backup_create({
                    'outputDir': str(app_data / 'backups'), '_marker': 'before_restore',
                    'includeData': restore_data, 'includeWebSession': restore_session,
                    'frontendState': marker.get('currentFrontend') or {},
                })
                if not (isinstance(backup_result, dict) and backup_result.get("code") == 0):
                    raise RuntimeError("无法创建恢复前安全备份")
                rollback = RestoreRollback(app_data, restore_dir)
                rollback_safe_to_remove = False
                safety_backup = backup_result['output']
                try:
                    attempt.update(phase='applying', archive=str(archive_path), revision=manifest['revision'],
                                   recoveryBackup=Path(safety_backup).name, recoveryDirectory=rollback.directory.name)
                    store_json(attempt_path, attempt)
                    staged_files = [path for path in staging.rglob('*') if path.is_file()]
                    for staged in staged_files:
                        relative = staged.relative_to(staging)
                        destination = app_data / relative
                        with staged.open('rb') as source_handle:
                            is_sqlite = source_handle.read(16) == b'SQLite format 3\x00'
                        with rollback.changing(destination):
                            if is_sqlite:
                                for suffix in ('-wal', '-shm', '-journal'):
                                    sidecar = destination.with_name(destination.name + suffix)
                                    if sidecar.exists():
                                        with rollback.changing(sidecar, sidecar_for=destination):
                                            sidecar.unlink()
                            os.replace(staged, destination)
                    if restore_frontend:
                        with rollback.changing(ready):
                            store_json(ready, {'revision': manifest['revision'], 'state': frontend})
                    marker_path.unlink()
                except Exception as exc:
                    failures = rollback.undo()
                    rollback_safe_to_remove = not failures
                    attempt['phase'] = 'rollbackIncomplete' if failures else 'rolledBack'
                    with suppress(OSError):
                        store_json(attempt_path, attempt)
                    if failures:
                        path = next(iter(failures))
                        return api_error(
                            f'应用备份失败：{exc}。未能完全撤销更改，{path.name}：{failures[path]}。'
                            f'已暂停自动恢复。安全备份位于 {safety_backup}，未还原的原件保留在 {rollback.directory}。',
                            restored=False, paused=True, rollbackIncomplete=True, recoveryBackup=safety_backup,
                            recoveryDirectory=str(rollback.directory),
                        )
                    return api_error(f'应用备份失败：{exc}。已撤销本次更改并暂停恢复，请取消安排后再重新选择。',
                                     restored=False, paused=True, recoveryBackup=safety_backup)
                else:
                    # The pending request is gone and the data is committed.
                    # A cleanup error must never trigger rollback or a replay.
                    try:
                        attempt_path.unlink()
                    except OSError as exc:
                        attempt['phase'] = 'committed'
                        with suppress(OSError):
                            store_json(attempt_path, attempt)
                        return api_error(f'文件已写入，但恢复标记未能清除：{exc}。请核对后取消安排。',
                                         restored=True, paused=True, preferencesReady=False,
                                         recoveryBackup=safety_backup, recoveryDirectory=str(rollback.directory))
                    rollback_safe_to_remove = True
                finally:
                    # This directory is created exclusively for this transaction.
                    if rollback_safe_to_remove:
                        shutil.rmtree(rollback.directory, ignore_errors=True)
            try:
                archive_path.unlink(missing_ok=True)
            except OSError:
                pass  # The transaction has already committed. Never replay it for a cleanup failure.
            return api_success('备份恢复完成', restored=True, restoredData=restore_data, restoredWebSession=restore_session,
                               manifest=manifest, preferencesReady=restore_frontend,
                               recoveryBackup=backup_result.get('output'), **import_info)
        except Exception as exc:
            if attempt_path is not None and paused_restore(attempt_path.parent):
                return api_error(f'应用待恢复备份失败：{exc}。已暂停自动恢复，请核对后取消安排。',
                                 restored=False, paused=True, preferencesReady=False)
            return api_error(f"应用待恢复备份失败：{exc}", restored=False)

    def maintenance_health(self):
        try:
            app_data = Path(Config.appDataDir)
            usage = shutil.disk_usage(app_data)
            capabilities = self.capabilities_get() if callable(getattr(self, "capabilities_get", None)) else {}
            checks = [
                {
                    "id": "app-data",
                    "name": "用户数据目录",
                    "ok": app_data.is_dir() and os.access(app_data, os.W_OK),
                    "detail": str(app_data),
                },
                {
                    "id": "disk",
                    "name": "可用磁盘空间",
                    "ok": usage.free >= 512 * 1024 * 1024,
                    "detail": f"可用 {usage.free / 1024 ** 3:.2f} GB，共 {usage.total / 1024 ** 3:.2f} GB",
                },
                {
                    "id": "python",
                    "name": "Python 运行时",
                    "ok": sys.version_info >= (3, 10),
                    "detail": platform.python_version(),
                },
            ]
            capability_values = capabilities.get("capabilities", {}) if isinstance(capabilities, dict) else {}
            restore_status = pending_info(app_data)
            restore_result = getattr(Config, 'startupRestoreResult', {})
            if restore_result.get('paused') and not restore_status.get('paused'):
                restore_result = {}
            if restore_result.get('deferred') and not (restore_status['pending'] or restore_status['preferencesReady']):
                restore_result = {}
            if restore_result.get('code', 0) != 0:
                checks.append({'id': 'restore', 'name': '上次恢复', 'ok': False, 'detail': restore_result.get('msg')})
            elif restore_result.get('restored'):
                categories = []
                if restore_result.get('restoredData'):
                    categories.append('应用数据')
                if restore_result.get('restoredWebSession'):
                    categories.append('网页采集会话')
                detail = '已恢复' + '、'.join(categories) if categories else '已读取界面偏好备份'
                if restore_result.get('importedTasks'):
                    detail += f'，合并了 {restore_result["importedTasks"]} 条旧版浏览器任务'
                if restore_result.get('fallbacks'):
                    detail += '，部分旧记录取自备份内的副本 ' + '、'.join(restore_result['fallbacks'])
                checks.append({'id': 'restore', 'name': '上次恢复', 'ok': True, 'detail': detail})
            core_count = len(checks)
            for item in checks:
                item['required'] = True
            for item in capability_values.values():
                checks.append(
                    {
                        "id": item.get("id"),
                        "name": item.get("name"),
                        "required": False,
                        "ok": bool(item.get("available")),
                        "partial": bool(item.get("partial")),
                        "detail": item.get("detail"),
                    }
                )
            return api_success(
                "健康检查完成",
                healthy=all(item["ok"] for item in checks[:core_count]),
                checks=checks,
                checkedAt=time.time(),
                appVersion=Config.appVersion,
                platform=Config.appSystem,
                recoveryBackup=restore_result.get('recoveryBackup', ''),
                restore=restore_status,
            )
        except Exception as exc:
            return api_error(f"健康检查失败：{exc}")

    def _maintenance_report(self, include_history):
        health = self.maintenance_health()
        if health.get('code') != 0:
            raise ValueError('无法生成环境摘要，请先检查应用状态')
        task_summary, workflow_summary = [], []
        if include_history and callable(getattr(self, 'task_list', None)):
            response = self.task_list({'limit': 20})
            for task in response.get('tasks', [])[:20]:
                task_summary.append({key: task.get(key) for key in ('method', 'status', 'createdAt', 'endedAt')})
        if include_history and callable(getattr(self, 'workflow_list', None)):
            response = self.workflow_list()
            for run in response.get('runs', [])[:20]:
                trigger = str(run.get('trigger') or '').split(':', 1)[0]
                workflow_summary.append({
                    'trigger': trigger if trigger in {'watch', 'schedule', 'manual'} else 'other',
                    **{key: run.get(key) for key in ('status', 'startedAt', 'endedAt')},
                })
        # Diagnostics are built from an allowlist. Detail strings and raw error
        # messages can include user-controlled filenames, URLs and document text.
        return {
            'schemaVersion': 2,
            'createdAt': time.time(),
            'application': {'name': Config.appName, 'version': Config.appVersion, 'platform': Config.appSystem},
            'runtime': {'python': platform.python_version(), 'implementation': platform.python_implementation(),
                        'architecture': platform.machine()},
            'system': {'platform': platform.system(), 'release': platform.release()},
            'health': {
                'healthy': health['healthy'],
                'checks': [
                    {'id': item['id'], 'required': item['required'], 'ok': item['ok'],
                     'partial': bool(item.get('partial'))}
                    for item in health['checks']
                ],
            },
            'recentTasks': task_summary,
            'recentWorkflowRuns': workflow_summary,
            'privacy': '仅包含系统版本、能力状态和所选运行摘要。排除本机路径、名称、输入参数、正文及原始错误。',
        }

    def maintenance_diagnostics(self, options: Dict | None = None):
        try:
            options = options or {}
            if options.get('previewId'):
                preview_id, payload = getattr(self, '_maintenance_preview', (None, None))
                if options['previewId'] != preview_id or not payload:
                    return api_error('诊断预览已变更，请重新生成预览')
            else:
                payload = self._maintenance_report(bool(options.get('includeHistory', True)))
            if options.get('dryRun'):
                preview_id = uuid.uuid4().hex
                self._maintenance_preview = (preview_id, payload)
                return api_success('已生成诊断预览', previewId=preview_id, report=payload)
            output_dir = Path(options.get('outputDir') or Config.downloadDir or Config.appDataDir).expanduser()
            target = output_dir / f'PPX_diagnostics_{time.strftime("%Y%m%d_%H%M%S")}.json'
            content = json.dumps(payload, ensure_ascii=False, indent=2)
            output = write_output(target, lambda path: path.write_text(content, encoding='utf-8'))
            return api_success('诊断报告已生成', output=str(output), report=payload)
        except Exception as exc:
            return api_error(f'生成诊断报告失败：{exc}')
