"""Line, word and character comparisons sharing one set of matching decisions."""
from __future__ import annotations

import difflib
import re

from api.core.context import checkpoint


_WORDS = re.compile(r'[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+|_+|[^\w\s]|\s+')
_CHARACTERS = re.compile(r'.', re.DOTALL)
_LINE_ENDINGS = ('\r', '\n', '\v', '\f', '\x1c', '\x1d', '\x1e', '\x85', '\u2028', '\u2029')


def _tokens(text, mode, ignore_space):
    if mode == 'lines':
        return text.splitlines()
    pattern = _WORDS if mode == 'words' else _CHARACTERS
    items = []
    start = 0
    for match in pattern.finditer(text):
        if ignore_space and match[0].isspace():
            continue
        # Preserve visual spacing around words even when it is ignored for matching.
        items.append(text[start:match.end()])
        start = match.end()
        if len(items) > 200_000:
            raise ValueError('比较项目总数不能超过 20 万，请缩小范围或改用按行比较')
    if items and start < len(text):
        items[-1] += text[start:]
    return items


def _sparse_matches(left, right, limit=64):
    """Bounded Myers search for small edits in a long, repetitive interval."""
    if abs(len(left) - len(right)) > limit:
        return None
    # Keep the furthest reachable left index on each diagonal and only
    # the matching spans that led there. A replacement costs two edits.
    frontier = {0: (0, ())}
    for _ in range(limit + 1):
        checkpoint()
        following = {}
        for diagonal, (i, matches) in frontier.items():
            j = i - diagonal
            start = i
            while i < len(left) and j < len(right) and left[i] == right[j]:
                i += 1
                j += 1
            if start < i:
                matches = (*matches, (start, start - diagonal, i - start))
            if i == len(left) and j == len(right):
                return matches
            if i < len(left) and i + 1 > following.get(diagonal + 1, (-1,))[0]:
                following[diagonal + 1] = (i + 1, matches)
            if j < len(right) and i > following.get(diagonal - 1, (-1,))[0]:
                following[diagonal - 1] = (i, matches)
        frontier = following
    return None


def _repeated_matches(left, right, matcher):
    """Recover anchors omitted by SequenceMatcher's popular-token heuristic."""
    matches = _sparse_matches(left, right)
    if matches is None:
        matches = matcher.get_matching_blocks()[:-1]
    score = sum(size for _, _, size in matches)
    # Prefer the same positions on a tie. For example, changing the first
    # and last characters of a long run should leave its middle in place.
    if len(left) == len(right):
        aligned, count = [], 0
        i = 0
        while i < len(left):
            if left[i] != right[i]:
                i += 1
                continue
            start = i
            while i < len(left) and left[i] == right[i]:
                i += 1
            count += i - start
            aligned.append((start, start, i - start))
            # Avoid turning a noisy input into tens of thousands of tiny
            # extra operations just to improve the approximate alignment.
            if len(aligned) > max(4096, len(matches)):
                return matches
        if count >= score:
            return aligned
    return matches


def _opcodes(left, right):
    """Fix common edges before the large-input heuristic can discard frequent words."""
    start, a, b = 0, len(left), len(right)
    while start < min(a, b) and left[start] == right[start]:
        start += 1
    while a > start and b > start and left[a - 1] == right[b - 1]:
        a -= 1
        b -= 1
    if start:
        yield 'equal', 0, start, 0, start
    checkpoint()
    if a > start or b > start:
        # Repeated runs can make a full SequenceMatcher search quadratic.
        large = (a - start) * (b - start) > 4_000_000
        old, new = left[start:a], right[start:b]
        matcher = difflib.SequenceMatcher(None, old, new, autojunk=large)
        if large and matcher.bpopular:
            matches = _repeated_matches(old, new, matcher)
            i = k = start
            for x, y, size in (*matches, (a - start, b - start, 0)):
                j, m = start + x, start + y
                if i < j or k < m:
                    tag = 'insert' if i == j else 'delete' if k == m else 'replace'
                    yield tag, i, j, k, m
                if size:
                    yield 'equal', j, j + size, m, m + size
                i, k = j + size, m + size
        else:
            for tag, i, j, k, m in matcher.get_opcodes():
                yield tag, i + start, j + start, k + start, m + start
    if a < len(left):
        yield 'equal', a, len(left), b, len(right)


def _groups(opcodes, context):
    """Keep only the requested context, in the same coordinates as the side-by-side view."""
    group = []
    for offset, (tag, i, j, a, b) in enumerate(opcodes):
        if tag != 'equal':
            group.append((tag, i, j, a, b))
            continue
        before = min(context, j - i)
        if group and group[-1][0] != 'equal':
            if j - i <= 2 * context and offset + 1 < len(opcodes):
                group.append((tag, i, j, a, b))
                continue
            if before:
                group.append((tag, i, i + before, a, a + before))
            yield group
        group = [(tag, j - before, j, b - before, b)] if before else []
    if group and group[-1][0] != 'equal':
        yield group


def _format_range(start, stop):
    length = stop - start
    if length == 1:
        return str(start + 1)
    return f'{start + 1 if length else start},{length}'


def _unified_lines(opcodes, left, right, left_label, right_label, context, left_closed, right_closed):
    # Calling difflib.unified_diff on the raw inputs would recompute different
    # matches when the user opted to ignore whitespace or letter case.
    started = False
    for group in _groups(opcodes, context):
        checkpoint()
        if not started:
            yield '--- ' + left_label
            yield '+++ ' + right_label
            started = True
        old_range = _format_range(group[0][1], group[-1][2])
        new_range = _format_range(group[0][3], group[-1][4])
        yield f'@@ -{old_range} +{new_range} @@'
        for tag, i, j, a, b in group:
            if tag in {'replace', 'delete', 'equal'}:
                for index in range(i, j):
                    yield (' ' if tag == 'equal' else '-') + left[index]
                    if index == len(left) - 1 and not left_closed:
                        yield r'\ No newline at end of file'
            if tag in {'replace', 'insert'}:
                for index in range(a, b):
                    yield '+' + right[index]
                    if index == len(right) - 1 and not right_closed:
                        yield r'\ No newline at end of file'


def _limited_diff(lines):
    parts = []
    size = 0
    for line in lines:
        size += len(line) + 1
        if size > 500_000:
            return '\n'.join(parts), True
        parts.append(line)
    return '\n'.join(parts), False


def compare(options):
    original = str(options.get('left') or '')
    revised = str(options.get('right') or '')
    if max(len(original), len(revised)) > 1_000_000:
        raise ValueError('单侧文本不能超过 100 万字符')
    mode = str(options.get('mode') or 'lines').lower()
    if mode not in {'lines', 'words', 'chars'}:
        raise ValueError('请选择按行、按词或按字符比较')
    ignore_space = bool(options.get('ignoreWhitespace'))
    ignore_case = bool(options.get('ignoreCase'))
    left = _tokens(original, mode, ignore_space)
    right = _tokens(revised, mode, ignore_space)
    if len(left) + len(right) > 200_000:
        raise ValueError('比较项目总数不能超过 20 万，请缩小范围或改用按行比较')
    left_closed = original.endswith(_LINE_ENDINGS)
    right_closed = revised.endswith(_LINE_ENDINGS)

    def keys(items, closed):
        result = []
        for index, item in enumerate(items):
            value = re.sub(r'\s+', ' ', item).strip() if ignore_space else item
            if ignore_case:
                value = value.casefold()
            missing_end = mode == 'lines' and not ignore_space and index == len(items) - 1 and not closed
            result.append((value, missing_end))
        return result

    opcodes = list(_opcodes(keys(left, left_closed), keys(right, right_closed)))
    operations = []
    stats = {'added': 0, 'removed': 0, 'unchanged': 0, 'changedGroups': 0}
    for tag, i, j, a, b in opcodes:
        operation = {
            'type': tag, 'left': left[i:j], 'right': right[a:b], 'leftStart': i + 1, 'rightStart': a + 1,
        }
        if mode == 'lines':
            operation['leftNoNewline'] = i < j and j == len(left) and not left_closed
            operation['rightNoNewline'] = a < b and b == len(right) and not right_closed
        operations.append(operation)
        if tag == 'equal':
            stats['unchanged'] += j - i
        else:
            stats['removed'] += j - i
            stats['added'] += b - a
            stats['changedGroups'] += 1

    diff, truncated = '', False
    total = len(left) + len(right)
    similarity = 2 * stats['unchanged'] / total if total else 1.0
    percent = round(similarity * 100, 1)
    if 0 < similarity < 1 and percent in (0, 100):
        # Keep a one-character edit visible even at the 200,000-token limit.
        percent = round(similarity * 100, 4)
    if mode == 'lines' and stats['changedGroups']:
        raw_context = options.get('contextLines')
        context = 3 if raw_context in (None, '') else max(0, min(20, int(raw_context)))
        left_label = ' '.join(str(options.get('leftLabel') or '左侧').splitlines())
        right_label = ' '.join(str(options.get('rightLabel') or '右侧').splitlines())
        diff, truncated = _limited_diff(
            _unified_lines(opcodes, left, right, left_label, right_label, context, left_closed, right_closed)
        )
    return {
        'mode': mode, 'operations': operations, 'stats': stats, 'similarity': percent,
        'identical': similarity == 1.0, 'unifiedDiff': diff, 'diffTruncated': truncated,
    }
