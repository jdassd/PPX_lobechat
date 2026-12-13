"""Versioned SQLite records; imports legacy JSON once without deleting it."""
from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from api.core.database import migrate_database


def _create_records(connection):
    connection.execute('CREATE TABLE IF NOT EXISTS state_meta (namespace TEXT PRIMARY KEY, payload TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS state_records (namespace TEXT, collection TEXT, id TEXT, position INTEGER NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(namespace, collection, id))')


def _index_records(connection):
    connection.execute('CREATE INDEX IF NOT EXISTS state_record_order ON state_records(namespace, collection, position)')


class StateStore:
    def __init__(self, root):
        self.path = Path(root) / 'workbench.sqlite3'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.upgrade_backup = migrate_database(self.path, {1: _create_records, 2: _index_records})

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def load(self, namespace, legacy_path, default):
        with self.connect() as connection:
            # Metadata and collection rows must belong to the same snapshot.
            connection.execute('BEGIN')
            row = connection.execute('SELECT payload FROM state_meta WHERE namespace=?', (namespace,)).fetchone()
            if not row:
                connection.rollback()
                connection.execute('BEGIN IMMEDIATE')
                # A second reader or writer may have imported the same legacy
                # namespace while we were waiting for the write lock.
                row = connection.execute('SELECT payload FROM state_meta WHERE namespace=?', (namespace,)).fetchone()
                if not row:
                    payload = self._read_legacy(legacy_path, default)
                    self._save(connection, namespace, payload)
                    return payload
            result = json.loads(row[0])
            collections = result.pop('_collections', [])
            for collection in collections:
                result[collection] = [json.loads(record[0]) for record in connection.execute(
                    'SELECT payload FROM state_records WHERE namespace=? AND collection=? ORDER BY position', (namespace, collection))]
            for name, reference in result.pop('_latestRecords', {}).items():
                if not isinstance(reference, dict) or reference.get('collection') not in collections:
                    continue
                source = result.get(reference['collection']) or []
                latest = next((item for item in source if isinstance(item, dict) and item.get('id') == reference.get('id')), None)
                if latest is not None:
                    result[name] = latest
            return result

    @staticmethod
    def _read_legacy(legacy_path, default):
        legacy = Path(legacy_path)
        payload = default
        candidates = [legacy, legacy.with_suffix('.bak')]
        errors = []
        for candidate in candidates:
            if not candidate.exists():
                continue
            try:
                payload = json.loads(candidate.read_text(encoding='utf-8-sig'))
                if not isinstance(payload, dict):
                    raise ValueError('记录根节点必须为对象')
                backup = candidate.with_name(candidate.name + '.pre-sqlite.bak')
                if not backup.exists():
                    shutil.copy2(candidate, backup)
                break
            except (OSError, ValueError) as exc:
                errors.append(str(exc))
        else:
            if errors:
                raise ValueError('旧记录损坏，已保留原文件：' + '; '.join(errors))
        return payload

    def save(self, namespace, payload):
        with self.connect() as connection:
            self._save(connection, namespace, payload)

    @staticmethod
    def _save(connection, namespace, payload):
        collections = {key: value for key, value in payload.items() if isinstance(value, list)}
        metadata = {key: value for key, value in payload.items() if key not in collections}
        metadata.pop('_latestRecords', None)
        # A full replacement cannot reuse summary rows from an earlier snapshot.
        connection.executemany('DELETE FROM state_records WHERE namespace=? AND collection=?',
                               ((namespace, name + ':index') for name in collections))
        metadata['_collections'] = list(collections)
        connection.execute('INSERT OR REPLACE INTO state_meta VALUES (?, ?)',
                           (namespace, json.dumps(metadata, ensure_ascii=False)))
        for collection, items in collections.items():
            previous = {row[0]: (row[1], row[2]) for row in connection.execute(
                'SELECT id, position, payload FROM state_records WHERE namespace=? AND collection=?', (namespace, collection))}
            seen = set()
            for position, item in enumerate(items):
                identity = str(item.get('id') or position) if isinstance(item, dict) else str(position)
                seen.add(identity)
                encoded = json.dumps(item, ensure_ascii=False)
                if previous.get(identity) != (position, encoded):
                    connection.execute('INSERT OR REPLACE INTO state_records VALUES (?, ?, ?, ?, ?)',
                                       (namespace, collection, identity, position, encoded))
            connection.executemany('DELETE FROM state_records WHERE namespace=? AND collection=? AND id=?',
                                   [(namespace, collection, identity) for identity in previous.keys() - seen])

    def record(self, namespace, collection, identity, *, legacy_path=None, latest_key=None):
        """Read one saved record, including a pre-collection legacy result."""
        identity = str(identity)
        with self.connect() as connection:
            if legacy_path and not connection.execute(
                    'SELECT 1 FROM state_meta WHERE namespace=?', (namespace,)).fetchone():
                self.load(namespace, legacy_path, {})
            connection.execute('BEGIN')
            row = connection.execute(
                'SELECT payload FROM state_records WHERE namespace=? AND collection=? AND id=?',
                (namespace, collection, identity),
            ).fetchone()
            if row:
                return json.loads(row[0])
            if latest_key:
                data = connection.execute('SELECT payload FROM state_meta WHERE namespace=?', (namespace,)).fetchone()
                latest = json.loads(data[0]).get(latest_key) if data else None
                if isinstance(latest, dict) and str(latest.get('id') or 'legacy') == identity:
                    return latest
        return None

    def record_summaries(self, namespace, collection, legacy_path, summarize, *, latest_key=None):
        """Read compact rows. Older entries are decoded one at a time until replaced."""
        with self.connect() as connection:
            if not connection.execute('SELECT 1 FROM state_meta WHERE namespace=?', (namespace,)).fetchone():
                self.load(namespace, legacy_path, {})
            connection.execute('BEGIN')
            output = {}
            indexed = collection + ':index'
            for _identity, summary, raw in connection.execute(
                    'SELECT r.id, i.payload, CASE WHEN i.id IS NULL THEN r.payload END '
                    'FROM state_records r LEFT JOIN state_records i '
                    'ON i.namespace=r.namespace AND i.collection=? AND i.id=r.id '
                    'WHERE r.namespace=? AND r.collection=? ORDER BY r.position',
                    (indexed, namespace, collection)):
                value = json.loads(summary) if summary else summarize(json.loads(raw))
                if value:
                    output[str(value['id'])] = value
            if latest_key:
                data = connection.execute('SELECT payload FROM state_meta WHERE namespace=?', (namespace,)).fetchone()
                latest = (json.loads(data[0]).get(latest_key) or {}) if data else {}
                if isinstance(latest, dict) and str(latest.get('id') or 'legacy') not in output:
                    value = summarize(latest)
                    if value:
                        output[value['id']] = value
            return list(output.values())

    def update_records(self, namespace, collection, items=(), *, remove_ids=(), metadata=None):
        """Commit edits to existing rows and collection settings in one transaction.

        The caller has already loaded this collection. Do not replace unrelated
        rows or renumber the entire history just to change a pause flag.
        """
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            if metadata:
                row = connection.execute('SELECT payload FROM state_meta WHERE namespace=?', (namespace,)).fetchone()
                if not row:
                    raise ValueError('本地记录未初始化，请重新打开应用')
                value = json.loads(row[0])
                value.update(metadata)
                connection.execute('UPDATE state_meta SET payload=? WHERE namespace=?',
                                   (json.dumps(value, ensure_ascii=False), namespace))
            for item in items:
                updated = connection.execute(
                    'UPDATE state_records SET payload=? WHERE namespace=? AND collection=? AND id=?',
                    (json.dumps(item, ensure_ascii=False), namespace, collection, str(item['id'])))
                if updated.rowcount != 1:
                    raise ValueError('原任务记录已变化，请重新打开应用后核对')
                connection.execute('DELETE FROM state_records WHERE namespace=? AND collection=? AND id=?',
                                   (namespace, collection + ':index', str(item['id'])))
            connection.executemany('DELETE FROM state_records WHERE namespace=? AND collection=? AND id=?',
                                   ((namespace, name, str(identity)) for identity in remove_ids
                                    for name in (collection, collection + ':index')))

    def save_record(self, namespace, collection, item, legacy_path, *, latest_key=None, prepend=False, summary=None):
        """Change one record without reading or serializing the rest of the collection."""
        identity = str(item['id'])
        encoded = json.dumps(item, ensure_ascii=False)
        with self.connect() as connection:
            initialized = connection.execute('SELECT 1 FROM state_meta WHERE namespace=?', (namespace,)).fetchone()
            if not initialized:
                self.load(namespace, legacy_path, {})
            connection.execute('BEGIN IMMEDIATE')
            metadata = json.loads(connection.execute(
                'SELECT payload FROM state_meta WHERE namespace=?', (namespace,)).fetchone()[0])
            names = metadata.setdefault('_collections', [])
            changed = collection not in names
            if changed:
                names.append(collection)
            if latest_key:
                # Early web imports stored just one result in the metadata.
                # Materialize it once before the compatibility pointer moves.
                previous = metadata.get(latest_key)
                if isinstance(previous, dict) and previous.get('rows'):
                    previous_id = str(previous.get('id') or 'legacy')
                    if previous_id != identity and not connection.execute(
                        'SELECT 1 FROM state_records WHERE namespace=? AND collection=? AND id=?',
                        (namespace, collection, previous_id),
                    ).fetchone():
                        previous['id'] = previous_id
                        connection.execute(
                            'INSERT OR IGNORE INTO state_records VALUES (?, ?, ?, '
                            '(SELECT COALESCE(MAX(position), -1) + 1 FROM state_records WHERE namespace=? AND collection=?), ?)',
                            (namespace, collection, previous_id, namespace, collection, json.dumps(previous, ensure_ascii=False)),
                        )
                if summary is None:
                    metadata[latest_key] = item
                    metadata.get('_latestRecords', {}).pop(latest_key, None)
                else:
                    metadata.pop(latest_key, None)
                    metadata.setdefault('_latestRecords', {})[latest_key] = {
                        'collection': collection, 'id': identity,
                    }
            if changed or latest_key:
                connection.execute('UPDATE state_meta SET payload=? WHERE namespace=?',
                                   (json.dumps(metadata, ensure_ascii=False), namespace))
            position = connection.execute(
                'SELECT position FROM state_records WHERE namespace=? AND collection=? AND id=?',
                (namespace, collection, identity),
            ).fetchone()
            if position is None:
                order = 'COALESCE(MIN(position), 1) - 1' if prepend else 'COALESCE(MAX(position), -1) + 1'
                position = connection.execute(
                    f'SELECT {order} FROM state_records WHERE namespace=? AND collection=?',
                    (namespace, collection),
                ).fetchone()
            connection.execute('INSERT OR REPLACE INTO state_records VALUES (?, ?, ?, ?, ?)',
                               (namespace, collection, identity, position[0], encoded))
            if summary is not None:
                connection.execute('INSERT OR REPLACE INTO state_records VALUES (?, ?, ?, ?, ?)',
                                   (namespace, collection + ':index', identity, position[0],
                                    json.dumps(summary, ensure_ascii=False)))
            else:
                connection.execute('DELETE FROM state_records WHERE namespace=? AND collection=? AND id=?',
                                   (namespace, collection + ':index', identity))

    def backup(self, target):
        with self.connect() as source:
            destination = sqlite3.connect(target)
            try:
                source.backup(destination)
            finally:
                destination.close()
