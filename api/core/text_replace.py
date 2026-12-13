"""Ordered literal and regular-expression replacements with per-rule feedback."""
from __future__ import annotations

import re

from api.core.context import checkpoint

_FLAGS = {
    'ignorecase': re.IGNORECASE, 'multiline': re.MULTILINE, 'dotall': re.DOTALL,
    'unicode': re.UNICODE, 'verbose': re.VERBOSE,
}


def _pattern(rule, search):
    regex = bool(rule.get('regex'))
    flags = 0 if rule.get('caseSensitive', True) else re.IGNORECASE
    source = search if regex else re.escape(search)
    if regex:
        names = rule.get('flags') or []
        if isinstance(names, str):
            names = [names]
        for name in names:
            flags |= _FLAGS.get(str(name).lower(), 0)
        if rule.get('multiline'):
            flags |= re.MULTILINE
    if rule.get('wholeWord'):
        # Leading global flags such as (?i) must remain before the surrounding group.
        prefix = re.match(r'^(?:\(\?[aiLmsux]+\))*', source)[0]
        source = prefix + r'(?<!\w)(?:' + source[len(prefix):] + r')(?!\w)'
    return re.compile(source, flags)


def _apply(result, rule, search, replacement, limit, growth_left, preview):
    pattern = _pattern(rule, search)
    expand_groups = bool(rule.get('regex')) and '\\' in replacement
    if expand_groups:
        # Validate group references even if the pattern has no match in this text.
        pattern.sub(replacement, '', count=1)
    sample = {}
    count = 0

    def replace(match):
        nonlocal growth_left, count
        if count % 1024 == 0:
            checkpoint()
        count += 1
        value = match.expand(replacement) if expand_groups else replacement
        start, end = match.span()
        growth_left -= max(0, len(value) - (end - start))
        if growth_left < 0:
            raise ValueError('累计新增超过 16,777,216 个字符，请检查规则是否反复扩展内容')
        if preview and not sample:
            prefix, suffix = result[max(start - 24, 0):start], result[end:end + 24]
            before = result[start:min(start + 80, end)] + ('…' if end - start > 80 else '')
            after = value[:80] + ('…' if len(value) > 80 else '')
            sample.update(line=result.count('\n', 0, start) + 1, before=prefix + before + suffix,
                          after=prefix + after + suffix)
        return value

    updated = pattern.sub(replace, result, count=limit)
    return updated, count, sample, growth_left


def replace_text(options):
    rules = options.get('rules')
    if not isinstance(rules, list) or not rules:
        raise ValueError('请至少添加一条替换规则')
    result = options.get('content') or ''
    report = []
    growth_left = 16 * 1024 * 1024
    for index, rule in enumerate(rules, start=1):
        checkpoint()
        if not isinstance(rule, dict):
            raise ValueError(f'第 {index} 条规则格式错误')
        if not rule.get('enabled', True):
            continue
        search = rule.get('search') or rule.get('pattern') or ''
        if not search:
            continue
        replacement = rule.get('replace')
        replacement = rule.get('value', '') if replacement is None else replacement
        if not isinstance(search, str) or not isinstance(replacement, str):
            raise ValueError(f'第 {index} 条规则的查找和替换内容必须是文本')
        limit = rule.get('limit')
        if limit is None or limit == '':
            limit = 0
        if not re.fullmatch('[0-9]+', str(limit)):
            raise ValueError(f'第 {index} 条规则的次数上限必须是非负整数')
        try:
            result, count, sample, growth_left = _apply(
                result, rule, search, replacement, int(limit), growth_left, bool(options.get('dryRun')),
            )
        except (re.error, ValueError, IndexError, TypeError, OverflowError) as exc:
            raise ValueError(f'第 {index} 条规则有误，{exc}') from exc
        report.append({
            'index': index, 'search': search, 'replacement': replacement, 'count': count, **sample,
        })
    if not report:
        raise ValueError('请至少启用一条包含查找内容的规则')
    return {'result': result, 'replaced': sum(row['count'] for row in report), 'report': report}
