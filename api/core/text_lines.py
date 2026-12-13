"""Unicode-aware case conversion, line sorting and frequency reports."""
from __future__ import annotations

import re
from collections import Counter

from api.core.context import checkpoint


def _words(text):
    # Keep non-Latin words and group capital runs (HTTPServer -> HTTP, Server).
    for chunk in re.findall(r'[^\W_]+', text):
        start = 0
        for index in range(1, len(chunk)):
            current = chunk[index]
            previous = chunk[index - 1]
            next_lower = index + 1 < len(chunk) and chunk[index + 1].islower()
            if current.isupper() and (not previous.isupper() or next_lower):
                yield chunk[start:index].lower()
                start = index
        yield chunk[start:].lower()


def _sentence(text):
    lowered = text.lower()
    output = []
    first = True
    for index, char in enumerate(lowered):
        if first and char.isalpha():
            output.append(char.upper())
            first = False
        else:
            output.append(char)
        if char in '\r\n。！？' or (char in '.!?' and lowered[index + 1:index + 2].isspace()):
            first = True
    return ''.join(output)


def transform(content, mode, per_line):
    builtin = {
        'upper': str.upper, 'lower': str.lower, 'title': str.title,
        'sentence': _sentence, 'swap': str.swapcase,
    }
    if mode not in builtin and mode not in {'camel', 'pascal', 'snake', 'kebab', 'constant'}:
        raise ValueError('未知转换类型')

    def convert(text):
        if mode in builtin:
            return builtin[mode](text)
        words = list(_words(text))
        if mode in {'snake', 'kebab', 'constant'}:
            value = ('-' if mode == 'kebab' else '_').join(words)
            return value.upper() if mode == 'constant' else value
        return ''.join(word if mode == 'camel' and index == 0 else word.capitalize()
                       for index, word in enumerate(words))

    if not per_line:
        return convert(content)
    parts = re.split(r'(\r\n|[\r\n])', content)
    for index in range(0, len(parts), 2):
        if not index % 4096:
            checkpoint()
        parts[index] = convert(parts[index])
    return ''.join(parts)


def _natural_key(text):
    parts = []
    for index, part in enumerate(re.split(r'([0-9]+)', text)):
        if index % 2:
            # Avoid integer conversion limits for long account numbers or file identifiers.
            significant = part.lstrip('0') or '0'
            parts.append((len(significant), significant))
        else:
            parts.append(part)
    return parts


def process_lines(options):
    content = options.get('content') or ''
    action = str(options.get('operation') or 'deduplicate').lower()
    if action not in {'deduplicate', 'sort', 'frequency'}:
        raise ValueError('未知行处理类型')
    trim = bool(options.get('trimWhitespace', True))
    keep_empty = bool(options.get('keepEmpty', False))
    keep_duplicates = action == 'sort' and bool(options.get('keepDuplicates'))
    sensitive = bool(options.get('caseSensitive', True))
    key = (lambda line: line) if sensitive else str.casefold
    lines = content.splitlines()
    originals = {}
    counts = Counter()
    output = []
    effective = 0
    for index, raw in enumerate(lines):
        if not index % 2048:
            checkpoint()
        line = raw.strip() if trim else raw
        if not line and not keep_empty:
            continue
        effective += 1
        identity = key(line)
        if keep_duplicates or identity not in originals:
            output.append(line)
        originals.setdefault(identity, line)
        if action == 'frequency':
            counts[identity] += 1
    stats = {
        'originalCount': len(lines), 'effectiveCount': effective, 'uniqueCount': len(originals),
        'duplicateCount': effective - len(originals), 'skippedEmpty': len(lines) - effective,
        'removedCount': effective - len(output), 'outputCount': len(output),
    }
    if action == 'frequency':
        limit = options.get('frequencyLimit')
        if limit is None:
            limit = 100
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError('频次展示数量须为非负整数，0 表示全部')
        frequency = [{'value': originals[identity], 'count': amount}
                     for identity, amount in counts.most_common(limit or None)]
        stats['outputCount'] = len(frequency)
        return {'frequency': frequency, 'stats': stats, 'truncated': len(frequency) < len(originals)}
    if action == 'sort':
        method = str(options.get('sortMethod') or 'alpha').lower()
        sort_key = {'length': len, 'alpha': key, 'natural': lambda line: _natural_key(key(line))}.get(method)
        if not sort_key:
            raise ValueError('未知排序方式')
        output.sort(key=sort_key, reverse=bool(options.get('descending')))
    # splitlines treats the final separator as a terminator. Terminate an
    # actual last blank line so a second pass will still see that blank line.
    separator = '\n'
    closed = False
    if keep_empty and output:
        boundary = re.search(r'\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]', content)
        if boundary:
            separator = boundary[0]
        closed = not output[-1] or content.endswith(('\r', '\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029'))
    result = separator.join(output) + (separator if closed else '')
    return {'result': result, 'stats': stats}
