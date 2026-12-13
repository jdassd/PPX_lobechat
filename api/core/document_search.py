"""Literal document search shared by trigram and older SQLite indexes."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from openpyxl.utils.cell import get_column_letter

from api.core.context import checkpoint


def document_metadata(raw):
    """Old and partially written location records must not break a results page."""
    try:
        metadata = json.loads(raw) if raw else {}
    except (TypeError, ValueError, RecursionError):
        return {}
    if not isinstance(metadata, dict):
        return {}
    if not isinstance(metadata.get('locations'), list):
        metadata.pop('locations', None)
    return metadata


def stored_ocr(metadata):
    """Older PDF records may only identify pages that actually needed OCR."""
    saved = metadata.get('ocr')
    if saved in (0, 1):
        return bool(saved)
    if any(isinstance(item, dict) and item.get('ocr') == 1 for item in metadata.get('locations', [])):
        return True
    # No OCR pages does not prove the option was off in a text-only PDF.
    return None


def _choice(options, key, allowed):
    value = options.get(key) or allowed[0]
    if value not in allowed:
        raise ValueError(f'搜索条件 {key} 无效')
    return value


def _terms(text, phrase=False):
    if '\x00' in text or len(text) > 4096:
        raise ValueError('搜索内容不能包含空字符，且不能超过 4096 个字符')
    values = [text] if phrase else list(dict.fromkeys(text.split()))
    if len(values) > 64:
        raise ValueError('一次最多搜索 64 个关键词')
    return values


def _date_ns(value, after=False):
    if not value:
        return None
    try:
        date = datetime.strptime(str(value), '%Y-%m-%d')
        if after:
            date += timedelta(days=1)
        return int(date.timestamp()) * 1_000_000_000
    except (ValueError, OverflowError, OSError) as exc:
        raise ValueError('请选择有效的修改日期') from exc


class Search:
    """Use FTS for candidates only. Always apply the user's literal matching rules."""

    def __init__(self, options):
        self.query = str(options.get('query') or '').strip()
        if not self.query:
            raise ValueError('请输入搜索关键词')
        self.limit = max(1, min(int(options.get('limit') or 50), 200))
        self.offset = max(0, int(options.get('offset') or 0))
        self.mode = _choice(options, 'matchMode', ('all', 'any', 'phrase'))
        self.scope = _choice(options, 'scope', ('all', 'title', 'content'))
        self.sort = _choice(options, 'sortBy', ('relevance', 'modified', 'indexed', 'title'))
        self.terms = _terms(self.query, self.mode == 'phrase')
        excluded = _terms(str(options.get('exclude') or '').strip())
        flags = 0 if options.get('caseSensitive') else re.IGNORECASE

        def pattern(term):
            literal = re.escape(term)
            return rf'(?<!\w){literal}(?!\w)' if options.get('wholeWord') else literal

        self.matches = [re.compile(pattern(term), flags) for term in self.terms]
        self.excluded = [re.compile(pattern(term), flags) for term in excluded]
        self.highlight = re.compile('|'.join(pattern(term) for term in sorted(self.terms, key=len, reverse=True)), flags)
        self.filters = []
        self.args = []
        extension = str(options.get('extension') or '').lower().strip()
        if extension:
            self.filters.append('d.extension = ?')
            self.args.append('.' + extension.lstrip('.'))
        directory = str(options.get('directory') or '').strip()
        if directory:
            root = os.path.join(str(Path(directory).expanduser().resolve()), '')
            # An exact path prefix plus a separator, never LIKE. "%" and "_" are valid names.
            self.filters.append('substr(d.path, 1, length(?)) = ?' + (' COLLATE NOCASE' if os.name == 'nt' else ''))
            self.args.extend([root, root])
        start = _date_ns(options.get('modifiedFrom'))
        end = _date_ns(options.get('modifiedTo'), after=True)
        if start is not None and end is not None and start >= end:
            raise ValueError('修改日期的起始时间不能晚于结束时间')
        if start is not None:
            self.filters.append('d.mtime_ns >= ?')
            self.args.append(start)
        if end is not None:
            self.filters.append('d.mtime_ns < ?')
            self.args.append(end)

    def _fts_expression(self, tokenizer):
        if tokenizer != 'trigram':
            return ''
        # Trigrams cannot find one- or two-character words. For AND, longer terms
        # are still safe filters. For OR, any short term requires the fallback.
        words = [word for word in self.terms if len(word) >= 3]
        if not words or (self.mode == 'any' and len(words) != len(self.terms)):
            return ''
        operator = ' OR ' if self.mode == 'any' else ' AND '
        expression = operator.join('"' + word.replace('"', '""') + '"' for word in words)
        if self.scope != 'all':
            expression = f'{self.scope} : ({expression})'
        return expression

    def _matches(self, title, content):
        fields = (title,) if self.scope == 'title' else (content,) if self.scope == 'content' else (title, content)
        combine = any if self.mode == 'any' else all
        return combine(any(term.search(field) for field in fields) for term in self.matches) and not any(
            term.search(field) for term in self.excluded for field in fields
        )

    def _candidates(self, connection, expression):
        table, score = 'documents d', '0'
        filters = list(self.filters)
        args = list(self.args)
        if expression:
            table = 'documents_fts JOIN documents d ON d.path = documents_fts.path'
            score = 'bm25(documents_fts, 0, 3, 1)'
            filters.append('documents_fts MATCH ?')
            args.append(expression)
        where = ' WHERE ' + ' AND '.join(filters) if filters else ''
        body = "''" if self.scope == 'title' else 'd.content'
        rows = connection.execute(
            f'SELECT d.path, d.title, d.extension, d.size, d.indexed_at, d.mtime_ns, {score}, {body} FROM {table}{where}',
            args,
        )
        result = []
        for path, title, extension, size, indexed, modified, rank, content in rows:
            checkpoint()
            if not self._matches(title, content):
                continue
            if not expression and self.scope != 'content' and self.highlight.search(title):
                rank = -1
            result.append((path, title, extension, size, indexed, modified, rank))
        return result

    def _parts(self, value, start=0, end=None, hit=None):
        end = len(value) if end is None else end
        parts = []
        if hit:
            lo = max(start, hit.start() - 60)
            hi = min(end, max(hit.end() + 90, lo + 180))
            if lo > start:
                parts.append({'text': '…', 'highlight': False})
        else:
            lo, hi = start, end
        cursor = lo
        # Include one character of context for the whole-word lookahead.
        # A clipped "CATalog" must not highlight "CAT" at the excerpt edge.
        for match in self.highlight.finditer(value, lo, min(len(value), hi + 1)):
            if match.end() > hi:
                break
            if match.start() > cursor:
                parts.append({'text': value[cursor:match.start()], 'highlight': False})
            parts.append({'text': match.group(), 'highlight': True})
            cursor = match.end()
        if cursor < hi:
            parts.append({'text': value[cursor:hi], 'highlight': False})
        if hi < end:
            parts.append({'text': '…', 'highlight': False})
        return parts

    def _locations(self, content, metadata, hit):
        found = []
        if not hit:
            return found, False
        for location in metadata.get('locations') or []:
            if not isinstance(location, dict):
                continue
            start, end = location.get('start'), location.get('end')
            if not isinstance(start, int) or not isinstance(end, int) or not 0 <= start < end <= len(content):
                continue
            if hit.start() >= end:
                continue
            if hit.start() < start:
                hit = self.highlight.search(content, start)
                if not hit:
                    break
            if hit.start() >= end or hit.end() > end:
                continue
            if len(found) >= 20:
                return found, True
            item = {**location, 'parts': self._parts(content, start, end, hit)}
            if metadata.get('cellTabs') and item.get('sheet') and item.get('row'):
                column = content.count('\t', start, hit.start()) + 1
                if column <= 16384:
                    item['cell'] = f'{get_column_letter(column)}{item["row"]}'
            found.append(item)
            hit = self.highlight.search(content, end)
            if not hit:
                break
        return found, False

    def run(self, connection, source_state):
        # Keep one snapshot so a concurrent index update cannot mix counts, text and locations.
        connection.execute('BEGIN')
        row = connection.execute("SELECT value FROM index_meta WHERE key='tokenizer'").fetchone()
        expression = self._fts_expression(row[0] if row else '')
        try:
            matches = self._candidates(connection, expression)
        except sqlite3.OperationalError:
            if not expression:
                raise
            expression = ''
            matches = self._candidates(connection, '')
        order = {
            'relevance': lambda item: (item[6], -item[4], item[0]),
            'modified': lambda item: (-item[5], item[0]),
            'indexed': lambda item: (-item[4], item[0]),
            'title': lambda item: (item[1].casefold(), item[0]),
        }
        matches.sort(key=order[self.sort])
        selected = matches[self.offset:self.offset + self.limit]
        details = {}
        if selected:
            paths = [item[0] for item in selected]
            slots = ','.join('?' for _ in paths)
            body = "''" if self.scope == 'title' else 'd.content'
            rows = connection.execute(
                f'SELECT d.path, {body}, l.data FROM documents d LEFT JOIN document_locations l ON l.path=d.path '
                f'WHERE d.path IN ({slots})', paths,
            )
            for path, content, raw in rows:
                checkpoint()
                metadata = document_metadata(raw)
                hit = self.highlight.search(content) if self.scope != 'title' else None
                parts = self._parts(content, hit=hit) if hit else [{'text': content[:180], 'highlight': False}]
                locations, more = self._locations(content, metadata, hit)
                details[path] = {
                    'excerptParts': parts,
                    'excerpt': ''.join('<mark>' + part['text'] + '</mark>' if part['highlight'] else part['text'] for part in parts),
                    'locations': locations, 'moreLocations': more, 'truncated': bool(metadata.get('truncated')),
                    'ocr': Path(path).suffix.lower() == '.pdf' and bool(stored_ocr(metadata)),
                    'hasLocationIndex': 'locations' in metadata,
                }
        results = []
        for path, title, extension, size, indexed, modified, rank in selected:
            results.append({
                'path': path, 'title': title, 'extension': extension, 'size': size, 'indexedAt': indexed,
                'modifiedAt': modified / 1_000_000_000, 'sourceSignature': f'{size}:{modified}', 'score': rank,
                'titleParts': self._parts(title) if self.scope != 'content' else [{'text': title, 'highlight': False}],
                **details[path], **source_state(path, modified, size),
            })
        return {
            'results': results, 'query': self.query, 'total': len(matches),
            'limit': self.limit, 'offset': self.offset, 'hasMore': self.offset + len(results) < len(matches),
        }
