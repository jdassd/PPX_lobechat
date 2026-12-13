"""Planning and lifecycle of deferred, application-local restores."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import closing, contextmanager
from pathlib import Path, PureWindowsPath

from api.core.store import StateStore


_LEGACY_FILES = {
    'tasks': Path('tasks/history.json'),
    'workflows': Path('workflows/workflows.json'),
    'webauto': Path('webauto/results.json'),
}
_WORKBENCH = Path('workbench.sqlite3')
_WEB_PROFILE = ('webauto', 'browser-profile')
_BROWSER_HISTORY = re.compile(r'ppx-v([0-9]+)-tasks')
_MIGRATION_KEY = 'ppx-task-migration-v1'


def preference_key(key):
    return key.startswith('ppx-') and key != _MIGRATION_KEY and not _BROWSER_HISTORY.fullmatch(key)


def browser_history(state, records=None):
    """Recover all generations from old archives, without restoring localStorage flags."""
    sources = [key for key in state if _BROWSER_HISTORY.fullmatch(key)]
    damaged = skipped = 0
    seen = set()
    if sources:
        from api.tasks import legacy_task_record

        # Prefer the newest browser's copy of a task with the same id.
        for key in sorted(sources, key=lambda name: (len(name), name), reverse=True):
            try:
                entries = json.loads(state[key])
                if not isinstance(entries, list):
                    raise ValueError()
            except (TypeError, ValueError, RecursionError):
                damaged += 1
                continue
            for entry in entries:
                try:
                    task = legacy_task_record(entry)
                except (AttributeError, TypeError, ValueError, OverflowError, RecursionError):
                    task = None
                if not task:
                    skipped += 1
                elif task['id'] not in seen:
                    seen.add(task['id'])
                    if records is not None:
                        records.append(task)
    return {'count': len(seen), 'skipped': skipped, 'damaged': damaged, 'migrated': state.get(_MIGRATION_KEY) == 'done'}


def preference_record(path):
    """Even a truncated or invalid marker can be explicitly dismissed by its exact digest."""
    digest = hashlib.sha256()
    raw = bytearray()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(chunk)
            if len(raw) <= 64 * 1024 * 1024:
                raw.extend(chunk)
    try:
        if len(raw) > 64 * 1024 * 1024:
            raise ValueError()
        value = json.loads(raw)
        if (not isinstance(value, dict) or not isinstance(value.get('revision'), str)
                or not value['revision'].strip() or not isinstance(value.get('state'), dict)
                or not all(isinstance(item, str) for item in value['state'].values())):
            raise ValueError()
    except (ValueError, RecursionError):
        value = None
    return digest.hexdigest(), value


def store_json(path, value):
    temp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    try:
        with temp.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class RestoreRollback:
    """Keep the original files until the restore marker is successfully removed."""

    def __init__(self, app_data, directory):
        self.app_data = app_data
        self.directory = directory / f'rollback-{uuid.uuid4().hex}'
        self.directory.mkdir()
        self._changed = []

    @contextmanager
    def changing(self, target, *, sidecar_for=None):
        relative = target.relative_to(self.app_data)
        if target.is_symlink() or target.resolve() != target:
            raise ValueError(f'恢复目标已变更：{relative}')
        target.parent.mkdir(parents=True, exist_ok=True)
        previous = None
        if target.exists():
            previous = self.directory / 'originals' / relative
            if previous.exists():
                # An older archive can list a SQLite sidecar as a separate file.
                previous = self.directory / f'copy-{uuid.uuid4().hex}' / relative
            previous.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, previous)
        yield
        # A readable file may still be locked against removal or replacement.
        # Only reverse operations that actually changed the original.
        self._changed.append((target, previous, sidecar_for))

    def undo(self):
        failures = {}
        for target, previous, database in reversed(self._changed):
            if database in failures:
                # Never pair an old journal with an unrestored database.
                continue
            try:
                if previous is None:
                    target.unlink(missing_ok=True)
                else:
                    os.replace(previous, target)
            except OSError as exc:
                # Continue to recover independent files even if one is occupied.
                failures[target] = str(exc)
        return failures


def restore_dir(app_data, create=False):
    root = Path(app_data).resolve() / 'restore'
    if root.is_symlink() or root.resolve() != root:
        raise ValueError('应用恢复目录不能是符号链接或重定向目录')
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def paused_restore(root):
    """Only absence of the attempt marker authorizes an automatic restore."""
    path = root / 'in-progress.json'
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return {}
    except OSError:
        metadata = None
    try:
        if (metadata is None or metadata.st_size > 32768 or path.is_symlink()
                or not path.is_file() or path.resolve() != path):
            raise ValueError('无法核对上次恢复记录')
        attempt = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(attempt, dict):
            raise ValueError('上次恢复记录格式错误')
    except (OSError, ValueError, RecursionError, RuntimeError):
        attempt = {}
    reasons = {
        'preparing': '上次恢复在替换文件前停止。请取消安排，检查备份和磁盘空间后再重新选择。',
        'applying': '上次恢复在替换文件期间中断，可能只写入部分数据。请核对当前文件和恢复前的原件。',
        'rolledBack': '上次替换失败，已撤销本次更改。请取消安排，排除文件占用等问题后再重新选择。',
        'rollbackIncomplete': '上次恢复未能完全撤销，已保留安全备份和未还原的原件。请先核对当前数据。',
        'committed': '文件已恢复，但恢复标记未能清除。未继续写入界面偏好，请核对后取消安排。',
    }
    phase = attempt.get('phase')
    reason = reasons.get(phase) if isinstance(phase, str) else None
    result = {'paused': True, 'pauseReason': reason or '无法核对上次恢复状态，已停止自动恢复。请先核对当前数据。'}
    if phase == 'rollbackIncomplete':
        result['rollbackIncomplete'] = True
    # The UI can open these locations. Accept only direct children of PPX's
    # recovery directories, even if the marker was damaged or edited.
    for key, parent, pattern in (
        ('recoveryDirectory', root, r'rollback-[0-9a-f]{32}'),
        ('recoveryBackup', root.parent / 'backups', r'PPX_before_restore_[^:/\\]+\.zip'),
    ):
        name = attempt.get(key)
        if not isinstance(name, str) or not re.fullmatch(pattern, name):
            continue
        candidate = parent / name
        try:
            if candidate.resolve() == candidate and (candidate.is_dir() if key == 'recoveryDirectory' else candidate.is_file()):
                result[key] = str(candidate)
        except (OSError, RuntimeError, ValueError):
            continue
    return result


def staged_archive(root, marker):
    # Deleting staging files must never remove the original archive, even if a
    # marker from a previous installation contains an obsolete absolute path.
    raw = Path(str(marker.get('archive') or ''))
    path = root / raw.name
    if (not re.fullmatch(r'pending(?:-[0-9a-f]{32})?\.zip', raw.name)
            or raw != path or path.is_symlink() or path.resolve().parent != root):
        raise ValueError('待恢复记录路径无效，请取消后重新选择备份')
    return path


def member_path(name):
    if not isinstance(name, str) or not name or '\\' in name or '\0' in name:
        raise ValueError('备份包含无效路径')
    parts = name.rstrip('/').split('/')
    if (PureWindowsPath(name).drive or any(part in ('', '.', '..') or ':' in part for part in parts)
            or (os.name == 'nt' and any(part.endswith((' ', '.')) for part in parts))):
        raise ValueError('备份包含不安全路径')
    return Path(*parts)


def web_session_path(relative, *, include_parent=False):
    """The browser profile is optional. Collected results remain ordinary app data."""
    prefix = tuple(part.casefold() for part in relative.parts[:len(_WEB_PROFILE)])
    return prefix == _WEB_PROFILE or (include_parent and prefix == _WEB_PROFILE[:-1])


def selected_file(relative, *, data, web_session):
    """One inclusion rule for backup enumeration, impact counts and extraction."""
    return web_session if web_session_path(relative) else data


def web_session_summary(files):
    # Derive this from the verified member list, including pre-option archives.
    count = size = 0
    for item in files:
        if web_session_path(Path(item['path'])):
            count += 1
            size += int(item.get('size') or 0)
    return {'included': bool(count), 'count': count, 'totalBytes': size}


def restore_scope(options, manifest, frontend):
    """Apply the same independent selections when scheduling and at startup."""
    history = manifest['browserHistory']
    session = manifest['webSession']
    data = bool(options.get('restoreData', True))
    browser_tasks = bool(data and history['count'] and options.get('restoreBrowserTasks', history['defaultRestore']))
    return {
        'restoreData': data and (manifest['fileCount'] > session['count'] or browser_tasks),
        'restoreBrowserTasks': browser_tasks,
        'restoreWebSession': session['included'] and options.get('restoreWebSession') is True,
        'restoreFrontend': bool(options.get('restoreFrontend', True) and frontend),
    }


def _legacy_namespaces(files):
    return [name for name, path in _LEGACY_FILES.items() if path in files or path.with_suffix('.bak') in files]


def impact(app_data, manifest, frontend, include_browser=False, *, data=True, web_session=False):
    root = Path(app_data).resolve()
    added = replaced = 0
    examples = []
    entries = []
    paths = set()
    total_bytes = 0
    for entry in manifest.get('files', []):
        relative = member_path(entry['path'])
        if not selected_file(relative, data=data, web_session=web_session):
            continue
        entries.append(entry)
        paths.add(relative)
        total_bytes += int(entry.get('size') or 0)
    legacy = _legacy_namespaces(paths)
    implicit = _WORKBENCH not in paths and bool(legacy or include_browser)
    if implicit:
        # A JSON-only restore still changes the live database. Show it first, even
        # if the list of archive members is too long for the preview.
        entries = [{'path': _WORKBENCH.name, 'size': None}, *entries]
    checked = {root}
    for entry in entries:
        relative = member_path(entry['path'])
        target = root / relative
        parent = target.parent
        while parent not in checked:
            if parent.exists() and not parent.is_dir():
                raise ValueError(f'恢复目录被同名文件占用：{parent.relative_to(root)}')
            checked.add(parent)
            parent = parent.parent
        if target.is_symlink() or target.resolve() != target or (target.exists() and not target.is_file()):
            raise ValueError(f'恢复目标不可用：{relative}')
        exists = target.is_file()
        replaced += int(exists)
        added += int(not exists)
        if len(examples) < 12:
            examples.append({'path': relative.as_posix(), 'size': entry.get('size', 0), 'action': 'replace' if exists else 'add'})
    return {'add': added, 'replace': replaced, 'frontend': len(frontend), 'examples': examples,
            'totalBytes': total_bytes, 'implicitState': implicit,
            'legacyNamespaces': legacy if _WORKBENCH not in paths else []}


def _legacy_payload(root, name):
    """Use only sibling files in the selected source. Never cross from staging to live data."""
    source = root / _LEGACY_FILES[name]
    errors = []
    collections = {'tasks': ('tasks',), 'workflows': ('workflows', 'schedules', 'watches', 'runs'),
                   'webauto': ('collections',)}[name]
    for path in (source, source.with_suffix('.bak')):
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(payload, dict) or '_collections' in payload:
                raise ValueError('需要有效的记录对象')
            if name == 'webauto' and 'result' in payload:
                if not isinstance(payload['result'], dict) or not isinstance(payload['result'].get('rows'), list):
                    raise ValueError('采集结果格式无效')
            elif not any(key in payload for key in collections):
                raise ValueError('缺少记录列表')
            for key in collections:
                items = payload.get(key, [])
                if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                    raise ValueError(f'{key} 格式无效')
                if key == 'tasks' and any(not item.get('id') for item in items):
                    raise ValueError('任务缺少编号')
                if len({str(item.get('id') or i) for i, item in enumerate(items)}) != len(items):
                    raise ValueError(f'{key} 中有重复编号')
            return payload, path
        except (ValueError, OSError, RecursionError) as exc:
            errors.append(f'{path.name}（{exc}）')
    raise ValueError(f'旧版记录不可读取，未替换本机数据：{", ".join(errors) or source.name}')


def _database_namespaces(connection):
    if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
        raise ValueError('待恢复的工作台数据库一致性检查失败')
    connection.execute('SELECT namespace, collection, id, position, payload FROM state_records LIMIT 0')
    return {row[0] for row in connection.execute('SELECT namespace FROM state_meta')}


def _task_time(item):
    try:
        return float(item.get('createdAt') or 0)
    except (TypeError, ValueError, OverflowError):
        return 0


def prepare_workbench(staging, app_data, browser_tasks):
    """Validate and import legacy state into a disposable copy before replacing any live file."""
    staged = staging / _WORKBENCH
    current = app_data / _WORKBENCH
    legacy = [name for name, path in _LEGACY_FILES.items()
              if (staging / path).is_file() or (staging / path.with_suffix('.bak')).is_file()]
    archived = staged.is_file()
    summary = {'importedTasks': 0, 'fallbacks': []}
    if not archived and any((staging / (_WORKBENCH.name + suffix)).is_file()
                            for suffix in ('-wal', '-journal', '-shm')):
        raise ValueError('备份中的工作台数据库日志缺少对应的主文件')
    if not archived and not legacy and not browser_tasks:
        return summary

    with tempfile.TemporaryDirectory(prefix='ppx-state-', dir=staging.parent) as directory:
        scratch = Path(directory)
        working = scratch / _WORKBENCH
        if archived:
            with staged.open('rb') as handle:
                if handle.read(16) != b'SQLite format 3\x00':
                    raise ValueError('备份中的工作台数据库为空或格式无效')
            # Keep migration snapshots, temporary journals and WAL files out of
            # the final list of restore targets.
            for suffix in ('', '-wal', '-journal', '-shm'):
                source = staging / (_WORKBENCH.name + suffix)
                if source.is_file():
                    os.replace(source, scratch / source.name)
            with closing(sqlite3.connect(working, timeout=30)) as connection:
                tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if not {'state_meta', 'state_records'}.issubset(tables):
                    raise ValueError('备份中的工作台数据库缺少历史记录表')
        elif current.is_file():
            with closing(sqlite3.connect(current.as_uri() + '?mode=ro', uri=True, timeout=30)) as src, \
                    closing(sqlite3.connect(working)) as dst:
                src.backup(dst)
        store = StateStore(scratch)
        with store.connect() as connection:
            namespaces = _database_namespaces(connection)
        for name in legacy:
            # Modern backups can contain both the live database and the JSON
            # retained at first migration. Never overwrite a newer namespace.
            if archived and name in namespaces:
                continue
            payload, path = _legacy_payload(staging, name)
            if path.suffix == '.bak':
                summary['fallbacks'].append(path.relative_to(staging).as_posix())
            with store.connect() as connection:
                connection.execute('DELETE FROM state_records WHERE namespace=?', (name,))
            store.save(name, payload)
            namespaces.add(name)
        if browser_tasks:
            # A browser-only archive adds to the local task list. A restored
            # JSON task namespace or an archived database takes precedence.
            live = app_data / _LEGACY_FILES['tasks']
            if not archived and 'tasks' not in namespaces and (live.is_file() or live.with_suffix('.bak').is_file()):
                payload, _ = _legacy_payload(app_data, 'tasks')
            else:
                payload = store.load('tasks', scratch / 'unused.json', {'schemaVersion': 3, 'tasks': [], 'paused': False})
            tasks = payload.setdefault('tasks', [])
            seen = {str(item['id']) for item in tasks}
            additions = [item for item in browser_tasks if item['id'] not in seen]
            tasks.extend(additions)
            tasks.sort(key=_task_time, reverse=True)
            store.save('tasks', payload)
            summary['importedTasks'] = len(additions)
        with store.connect() as connection:
            # Publish one standalone database. No write-ahead log from the
            # private import directory can be required after this point.
            if connection.execute('PRAGMA journal_mode=DELETE').fetchone()[0].lower() != 'delete':
                raise ValueError('无法合并待恢复的工作台数据库日志')
            _database_namespaces(connection)
        os.replace(working, staged)
    return summary


def pending_info(app_data):
    root = restore_dir(app_data)
    marker_path = root / 'pending.json'
    preferences = root / 'preferences-ready.json'
    paused = paused_restore(root)
    result = {'pending': bool(paused) or marker_path.is_file(),
              'preferencesReady': not paused and preferences.is_file(), **paused}
    if result['preferencesReady']:
        try:
            digest, record = preference_record(preferences)
            result.update(preferencesDigest=digest, preferencesDamaged=record is None)
        except FileNotFoundError:
            result.update(preferencesReady=False)
        except OSError:
            result.update(preferencesDamaged=True)
    if result['pending']:
        try:
            marker = json.loads(marker_path.read_text(encoding='utf-8'))
            archive = staged_archive(root, marker)
            result.update(source=marker.get('source'), requestedAt=marker.get('requestedAt'),
                          restoreData=marker.get('restoreData', True), restoreFrontend=marker.get('restoreFrontend', True),
                          restoreWebSession=marker.get('restoreWebSession') is True,
                          restoreBrowserTasks=marker.get('restoreBrowserTasks', False),
                          revision=marker.get('revision'), available=archive.is_file())
        except (ValueError, OSError, TypeError, AttributeError, RecursionError, RuntimeError):
            result.update(available=False)
    return result
