#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local-only document text extraction and SQLite full-text search."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict

from api.core.context import TaskCancelled, checkpoint, iter_progress
from api.core.database import migrate_database
from api.core.document_extract import extract_located
from api.core.document_search import Search, document_metadata, stored_ocr
from api.utils.error_handler import api_error, api_success
from pyapp.config.config import Config

INDEX_EXTENSIONS = {'.pdf', '.docx', '.xlsx', '.xlsm', '.txt', '.md', '.markdown', '.csv', '.json', '.log'}


def _included_folder(name):
    return not name.startswith('.') and name not in {'node_modules', '__pycache__'}


class DocumentIndexMixin:
    """Persistent document index stored under the app data directory."""

    _document_index_boot_lock = threading.Lock()

    def _document_index_ensure(self) -> None:
        if getattr(self, '_document_index_ready', False):
            return
        with self._document_index_boot_lock:
            if getattr(self, '_document_index_ready', False):
                return
            index_dir = Path(Config.appDataDir) / 'document-index'
            index_dir.mkdir(parents=True, exist_ok=True)
            self._document_index_path = index_dir / 'documents.sqlite3'
            self._document_index_lock = threading.RLock()
            def initialize_schema(connection):
                connection.execute(
                    '''CREATE TABLE IF NOT EXISTS documents (
                        path TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        extension TEXT NOT NULL,
                        content TEXT NOT NULL,
                        mtime_ns INTEGER NOT NULL,
                        size INTEGER NOT NULL,
                        indexed_at REAL NOT NULL
                    )'''
                )
                connection.execute('CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
                connection.execute('CREATE TABLE IF NOT EXISTS document_locations (path TEXT PRIMARY KEY, data TEXT NOT NULL)')
                self._document_index_create_fts(connection)
            migrate_database(self._document_index_path, {1: initialize_schema})
            self._document_index_ready = True

    @contextmanager
    def _document_index_connect(self):
        connection = sqlite3.connect(str(self._document_index_path), timeout=30)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _document_index_create_fts(connection) -> None:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='documents_fts'").fetchone()
        if exists:
            return
        tokenizer = 'trigram'
        try:
            connection.execute("CREATE VIRTUAL TABLE documents_fts USING fts5(path UNINDEXED, title, content, tokenize='trigram')")
        except sqlite3.OperationalError:
            tokenizer = 'unicode61'
            connection.execute("CREATE VIRTUAL TABLE documents_fts USING fts5(path UNINDEXED, title, content, tokenize='unicode61')")
        connection.execute('INSERT INTO documents_fts(path, title, content) SELECT path, title, content FROM documents')
        connection.execute('INSERT OR REPLACE INTO index_meta(key, value) VALUES (?, ?)', ('tokenizer', tokenizer))

    @staticmethod
    def _document_index_source_state(path, mtime_ns, size):
        try:
            stat = Path(path).stat()
        except FileNotFoundError:
            return {'stale': True, 'missing': True, 'unavailable': False}
        except OSError:
            return {'stale': True, 'missing': False, 'unavailable': True}
        return {
            'stale': stat.st_mtime_ns != int(mtime_ns) or stat.st_size != int(size),
            'missing': False, 'unavailable': False,
        }

    def document_index_status(self, options=None):
        try:
            self._document_index_ensure()
            summary_only = isinstance(options, dict) and options.get('summaryOnly')
            with self._document_index_connect() as connection:
                count, total_size, updated_at = connection.execute(
                    'SELECT COUNT(*), COALESCE(SUM(size), 0), COALESCE(MAX(indexed_at), 0) FROM documents'
                ).fetchone()
                tokenizer_row = connection.execute("SELECT value FROM index_meta WHERE key='tokenizer'").fetchone()
                sources = [] if summary_only else connection.execute('SELECT path, mtime_ns, size FROM documents ORDER BY path').fetchall()
            stale_samples = []
            stale_documents = missing_documents = unavailable_documents = 0
            for path, mtime_ns, size in sources:
                checkpoint()
                state = self._document_index_source_state(path, mtime_ns, size)
                if state['stale']:
                    stale_documents += 1
                    missing_documents += int(state['missing'])
                    unavailable_documents += int(state['unavailable'])
                    if len(stale_samples) < 20:
                        reason = 'missing' if state['missing'] else 'unavailable' if state['unavailable'] else 'changed'
                        stale_samples.append({'path': path, 'reason': reason})
            # Read only the changed PDFs shown in the maintenance panel. Loading
            # every document's location list for a status request can be costly.
            changed_pdfs = {item['path']: item for item in stale_samples
                            if item['reason'] == 'changed' and Path(item['path']).suffix.lower() == '.pdf'}
            if changed_pdfs:
                slots = ','.join('?' for _ in changed_pdfs)
                with self._document_index_connect() as connection:
                    for path, data in connection.execute(
                            f'SELECT path, data FROM document_locations WHERE path IN ({slots})', tuple(changed_pdfs)):
                        changed_pdfs[path]['ocr'] = stored_ocr(document_metadata(data))
            result = {
                'documents': count, 'sourceBytes': total_size,
                'databaseBytes': self._document_index_path.stat().st_size if self._document_index_path.exists() else 0,
                'updatedAt': updated_at, 'tokenizer': tokenizer_row[0] if tokenizer_row else 'unicode61',
                'path': str(self._document_index_path), 'extensions': sorted(INDEX_EXTENSIONS),
            }
            if not summary_only:
                result.update(
                    freshDocuments=max(0, count - stale_documents), staleDocuments=stale_documents,
                    missingDocuments=missing_documents, unavailableDocuments=unavailable_documents, staleSamples=stale_samples,
                )
            return api_success(**result)
        except Exception as exc:
            return api_error(f'读取索引状态失败：{exc}')

    @staticmethod
    def _sources(options, extensions, failures):
        def paths(key):
            raw = options.get(key) or []
            if isinstance(raw, str):
                raw = [raw]
            if not isinstance(raw, (list, tuple)):
                raise ValueError('索引文件和目录参数必须是路径列表')
            for entry in raw:
                value = entry.get('path') if isinstance(entry, dict) else entry
                if value and str(value).strip():
                    yield Path(str(value)).expanduser()

        def failure(path, message):
            failures.append({'path': str(path), 'input': str(path), 'error': str(message)})

        candidates, directories = set(), set()
        recursive = bool(options.get('recursive', True))
        filtered = 0
        for raw in paths('files'):
            try:
                path = raw.resolve()
                if path.suffix.lower() not in INDEX_EXTENSIONS:
                    failure(path, '不支持此文件格式')
                elif path.suffix.lower() not in extensions:
                    filtered += 1
                elif not path.is_file():
                    failure(path, '文件不存在或无法访问')
                else:
                    candidates.add(path)
            except (OSError, ValueError, RuntimeError) as exc:
                failure(raw, exc)
        for raw in paths('directories'):
            try:
                root = raw.resolve()
                if not root.is_dir():
                    failure(root, '目录不存在或无法访问')
                    continue
                if root in directories:
                    continue
                directories.add(root)
                for directory, folders, names in os.walk(root, onerror=lambda exc: failure(exc.filename or root, exc)):
                    checkpoint()
                    folders[:] = [name for name in folders if recursive and _included_folder(name)]
                    for index, name in enumerate(names):
                        if index % 500 == 0:
                            checkpoint()
                        if name.startswith('~$') or Path(name).suffix.lower() not in extensions:
                            continue
                        candidate = Path(directory) / name
                        try:
                            if candidate.is_file():
                                candidates.add(candidate.resolve())
                        except (OSError, RuntimeError) as exc:
                            failure(candidate, exc)
            except (OSError, ValueError, RuntimeError) as exc:
                failure(raw, exc)
        return sorted(candidates), directories, filtered

    @staticmethod
    def _unchanged(connection, path, stat, options):
        if options.get('rebuild'):
            return False
        # Old indexes have the same text/locations schema. Read at most one PDF's
        # metadata at a time. A change in the PDF OCR setting never rebuilds other formats.
        row = connection.execute(
            "SELECT CASE WHEN d.extension = '.pdf' THEN l.data ELSE '' END "
            'FROM documents d JOIN document_locations l ON l.path = d.path '
            'WHERE d.path = ? AND d.mtime_ns = ? AND d.size = ?',
            (str(path), stat.st_mtime_ns, stat.st_size),
        ).fetchone()
        if not row:
            return False
        if path.suffix.lower() != '.pdf':
            return True
        return stored_ocr(document_metadata(row[0])) == bool(options.get('ocr'))

    @staticmethod
    def _save_indexed(connection, path, stat, content, locations):
        key = str(path)
        with connection:
            connection.execute(
                '''INSERT INTO documents(path, title, extension, content, mtime_ns, size, indexed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(path) DO UPDATE SET title=excluded.title, extension=excluded.extension,
                   content=excluded.content, mtime_ns=excluded.mtime_ns, size=excluded.size, indexed_at=excluded.indexed_at''',
                (key, path.stem, path.suffix.lower(), content, stat.st_mtime_ns, stat.st_size, time.time()),
            )
            connection.execute('DELETE FROM documents_fts WHERE path = ?', (key,))
            connection.execute('INSERT INTO documents_fts(path, title, content) VALUES (?, ?, ?)', (key, path.stem, content))
            connection.execute('INSERT OR REPLACE INTO document_locations(path, data) VALUES (?, ?)',
                               (key, json.dumps(locations, ensure_ascii=False, separators=(',', ':'))))

    @staticmethod
    def _prune_missing(connection, directories, extensions, recursive):
        if not directories:
            return 0
        removed = 0
        for key, extension in connection.execute('SELECT path, extension FROM documents').fetchall():
            checkpoint()
            path = Path(key)
            if extension not in extensions or path.name.startswith('~$'):
                continue
            if not any(
                root == path.parent or (recursive and root in path.parents
                                        and all(_included_folder(part) for part in path.parent.relative_to(root).parts))
                for root in directories
            ):
                continue
            try:
                path.stat()
            except FileNotFoundError:
                for table in ('documents', 'documents_fts', 'document_locations'):
                    connection.execute(f'DELETE FROM {table} WHERE path = ?', (key,))
                removed += 1
            except OSError:
                # A temporarily inaccessible file is not evidence that it was removed.
                continue
        return removed

    def document_index_build(self, options: Dict | None = None):
        try:
            self._document_index_ensure()
            options = options or {}
            requested = options.get('extensions') or []
            if isinstance(requested, str):
                requested = [item.strip() for item in requested.replace('，', ',').split(',') if item.strip()]
            extensions = {'.' + str(item).strip().lower().lstrip('.') for item in requested} if requested else set(INDEX_EXTENSIONS)
            extensions &= INDEX_EXTENSIONS
            if not extensions:
                raise ValueError('请选择可建立索引的文件类型')
            failures = []
            candidates, directories, filtered = self._sources(options, extensions, failures)
            if not candidates and not directories and not failures:
                raise ValueError('没有符合文件类型筛选的文件' if filtered else '请选择要建立索引的目录或文件')

            indexed = skipped = pruned = truncated = empty = 0
            warnings = []
            with self._document_index_connect() as connection:
                for path in iter_progress(candidates, '正在建立文档索引'):
                    try:
                        stat = path.stat()
                        if self._unchanged(connection, path, stat, options):
                            skipped += 1
                            continue
                        content, locations = extract_located(path, options)
                        after = path.stat()
                        if (after.st_size, after.st_mtime_ns) != (stat.st_size, stat.st_mtime_ns):
                            raise ValueError('文件在索引期间发生变化，请重试')
                        checkpoint()
                        with self._document_index_lock:
                            self._save_indexed(connection, path, stat, content, locations)
                        indexed += 1
                        truncated += int(locations['truncated'])
                        empty += int(not content)
                        if (locations['truncated'] or not content) and len(warnings) < 20:
                            warnings.append({'path': str(path), 'reason': 'truncated' if locations['truncated'] else 'empty'})
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        failures.append({'path': str(path), 'input': str(path), 'error': str(exc)})
                if options.get('prune') and directories:
                    with self._document_index_lock, connection:
                        pruned = self._prune_missing(connection, directories, extensions, bool(options.get('recursive', True)))
            success = bool(indexed or skipped or pruned or not failures)
            return api_success(
                f'新增或更新 {indexed} 个，跳过 {skipped} 个，清理 {pruned} 条失效记录，失败 {len(failures)} 个',
                indexed=indexed, skipped=skipped, pruned=pruned, filtered=filtered, scanned=len(candidates),
                truncated=truncated, empty=empty, warnings=warnings, failed=failures, failures=failures,
                partial=bool(failures and success), code=0 if success else -1,
            )
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'建立索引失败：{exc}')

    def document_index_search(self, options: Dict | str | None = None):
        try:
            self._document_index_ensure()
            search = Search({'query': options} if isinstance(options, str) else options or {})
            with self._document_index_connect() as connection:
                result = search.run(connection, self._document_index_source_state)
            return api_success(f'找到 {result["total"]} 个结果', **result)
        except Exception as exc:
            return api_error(f'搜索失败：{exc}')

    def document_index_remove(self, options: Dict | str | None = None):
        try:
            self._document_index_ensure()
            path = str(options.get('path') if isinstance(options, dict) else options or '')
            with self._document_index_lock, self._document_index_connect() as connection:
                connection.execute('DELETE FROM document_locations WHERE path = ?', (path,))
                connection.execute('DELETE FROM documents WHERE path = ?', (path,))
                connection.execute('DELETE FROM documents_fts WHERE path = ?', (path,))
                connection.commit()
            return api_success('已从索引移除', path=path)
        except Exception as exc:
            return api_error(f'移除索引失败：{exc}')

    def document_index_clear(self):
        try:
            self._document_index_ensure()
            with self._document_index_lock, self._document_index_connect() as connection:
                connection.execute('DELETE FROM document_locations')
                connection.execute('DELETE FROM documents')
                connection.execute('DELETE FROM documents_fts')
                connection.commit()
            return api_success('本地文档索引已清空')
        except Exception as exc:
            return api_error(f'清空索引失败：{exc}')
