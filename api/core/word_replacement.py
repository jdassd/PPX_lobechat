"""Literal Word replacements shared by the read-only preview and the exported copy."""
from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from itertools import accumulate

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from api.core.context import checkpoint

_PARAGRAPH, _RUN, _TEXT = (qn(name) for name in ('w:p', 'w:r', 'w:t'))
_TABLE = qn('w:tbl')
_CONTAINERS = {_TABLE, qn('w:tr'), qn('w:tc')}
_BREAKS = {qn('w:tab'): '\t', qn('w:br'): '\n', qn('w:cr'): '\n'}
_INVALID_XML = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]')


def compile_rules(options):
    rules = options.get('rules') or []
    if not rules and options.get('searchText'):
        rules = [{'search': options['searchText'], 'replace': options.get('replaceText')}]
    if not isinstance(rules, list):
        raise ValueError('替换规则必须是列表')
    if not any(options.get(key, True) for key in ('includeBody', 'includeTables', 'includeHeadersFooters')):
        raise ValueError('请至少选择一个替换范围')
    flags = 0 if options.get('matchCase', True) else re.IGNORECASE
    compiled = []
    for index, rule in enumerate(rules, 1):
        if not isinstance(rule, dict):
            raise ValueError(f'第 {index} 条替换规则格式错误')
        search = str(rule.get('search') or '')
        replacement = str(rule['replace']) if rule.get('replace') is not None else ''
        if not search:
            if replacement:
                raise ValueError(f'第 {index} 条规则缺少查找内容')
            continue
        if _INVALID_XML.search(search) or _INVALID_XML.search(replacement):
            raise ValueError(f'第 {index} 条规则包含 Word 不支持的控制字符')
        literal = re.escape(search.replace('\r\n', '\n').replace('\r', '\n'))
        if options.get('wholeWord'):
            literal = rf'(?<!\w){literal}(?!\w)'
        compiled.append((re.compile(literal, flags), replacement.replace('\r\n', '\n').replace('\r', '\n')))
    if not compiled:
        raise ValueError('请至少填写一条有效的查找内容')
    return compiled


def _stories(document, options):
    yield document.element.body, '正文'
    if not options.get('includeHeadersFooters', True):
        return
    # Accessing an undefined header's paragraphs would create a new header part.
    seen = set()
    for index, section in enumerate(document.sections, 1):
        for attr, label in (('header', '页眉'), ('footer', '页脚'), ('first_page_header', '首页页眉'),
                            ('first_page_footer', '首页页脚'), ('even_page_header', '偶数页页眉'),
                            ('even_page_footer', '偶数页页脚')):
            story = getattr(section, attr)
            if story.is_linked_to_previous:
                continue
            root = story._element
            if root not in seen:
                seen.add(root)
                yield root, f'第 {index} 节{label}'


def _text_groups(root, label, options):
    """Join adjacent styled runs, keeping fields, pictures and links as boundaries."""
    field_depth = 0
    for number, paragraph in enumerate(root.iter(_PARAGRAPH), 1):
        checkpoint()
        ancestor = paragraph.getparent()
        in_table = False
        while ancestor is not None and ancestor.tag in _CONTAINERS:
            in_table |= ancestor.tag == _TABLE
            ancestor = ancestor.getparent()
        # Text boxes, deleted revisions and protected content are outside the editable story.
        if ancestor is not root:
            continue
        enabled = options.get('includeTables', True) if in_table else label != '正文' or options.get('includeBody', True)
        area = label + ('表格' if in_table else '')
        nodes = []
        for child in paragraph:
            if child.tag in {qn('w:pPr'), qn('w:proofErr')}:
                continue
            if child.tag != _RUN:
                if nodes:
                    yield area, number, nodes
                    nodes = []
                continue
            for node in child:
                if node.tag == qn('w:rPr'):
                    continue
                if node.tag == qn('w:fldChar'):
                    phase = node.get(qn('w:fldCharType'))
                    if phase == 'begin':
                        field_depth += 1
                    elif phase == 'end':
                        field_depth = max(0, field_depth - 1)
                is_break = node.tag in _BREAKS and node.get(qn('w:type'), 'textWrapping') == 'textWrapping'
                if enabled and not field_depth and (node.tag == _TEXT or is_break):
                    nodes.append(node)
                elif nodes:
                    yield area, number, nodes
                    nodes = []
        if nodes:
            yield area, number, nodes


def _write_node(node, value):
    """Edit only the affected text node. Run.text would discard drawings and other siblings."""
    if node.tag == _TEXT and '\n' not in value and '\t' not in value:
        node.text = value
        if value.strip() != value:
            node.set(qn('xml:space'), 'preserve')
        return
    for part in re.split(r'([\n\t])', value):
        if not part:
            continue
        if part in ('\n', '\t'):
            new_node = OxmlElement('w:br' if part == '\n' else 'w:tab')
        else:
            new_node = OxmlElement('w:t')
            new_node.text = part
            if part.strip() != part:
                new_node.set(qn('xml:space'), 'preserve')
        node.addprevious(new_node)
    node.getparent().remove(node)


def _excerpt(text, match, replacement, area, paragraph, rule):
    start, end = match.span()
    return {
        'area': area, 'paragraph': paragraph, 'rule': rule,
        'prefix': ('…' if start > 28 else '') + text[max(0, start - 28):start],
        'before': text[start:min(start + 80, end)] + ('…' if end - start > 80 else ''),
        'after': replacement[:80] + ('…' if len(replacement) > 80 else ''),
        'suffix': text[end:end + 28] + ('…' if end + 28 < len(text) else ''),
    }


def replace_document(document, rules, options, *, sample_limit=0):
    counts = [0] * len(rules)
    samples = []
    # Bound additional text created by cascading rules without limiting the source document.
    growth_budget = 16 * 1024 * 1024
    for root, label in _stories(document, options):
        for area, paragraph, nodes in _text_groups(root, label, options):
            original = [_BREAKS.get(node.tag, node.text or '') for node in nodes]
            parts = original.copy()
            for rule_index, (pattern, replacement) in enumerate(rules):
                text = ''.join(parts)
                offsets = None
                edits = {}
                # Each rule sees its own input exactly once. Subsequent rules see the result.
                for match in pattern.finditer(text):
                    if offsets is None:
                        offsets = list(accumulate(map(len, parts), initial=0))
                    counts[rule_index] += 1
                    if counts[rule_index] % 1024 == 0:
                        checkpoint()
                    start, end = match.span()
                    growth_budget -= max(0, len(replacement) - (end - start))
                    if growth_budget < 0:
                        raise ValueError('替换累计新增超过 16,777,216 个字符，请检查规则是否反复扩展内容')
                    if len(samples) < sample_limit:
                        samples.append(_excerpt(text, match, replacement, area, paragraph, rule_index + 1))
                    first = bisect_right(offsets, start) - 1
                    last = bisect_left(offsets, end) - 1
                    # A cross-run replacement inherits only the first matched character's style.
                    for index in range(first, last + 1):
                        fragments, cursor = edits.get(index, ([], 0))
                        fragments.append(parts[index][cursor:max(0, start - offsets[index])])
                        if index == first:
                            fragments.append(replacement)
                        edits[index] = (fragments, min(len(parts[index]), end - offsets[index]))
                for index, (fragments, cursor) in edits.items():
                    fragments.append(parts[index][cursor:])
                    parts[index] = ''.join(fragments)
            for node, before, after in zip(nodes, original, parts, strict=False):
                if before != after:
                    _write_node(node, after)
    return {'replaced': sum(counts), 'ruleCounts': counts, 'samples': samples}
