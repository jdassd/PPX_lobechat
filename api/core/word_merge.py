"""Read DOCX section settings without rendering pages or decoding package media."""
from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PACKAGE_URI, PackURI
from docx.oxml.ns import qn
from lxml import etree

from api.core.context import TaskCancelled, checkpoint
from api.core.pdf_render import signature

_XML_OPTIONS = dict(resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False)
_BODY, _P, _PPR, _TBL, _SECT = (qn('w:' + name) for name in ('body', 'p', 'pPr', 'tbl', 'sectPr'))
_SIZES = {
    'A3': (297, 420), 'A4': (210, 297), 'A5': (148, 210), 'A6': (105, 148),
    'B4': (250, 353), 'B5': (176, 250), 'Letter': (215.9, 279.4), 'Legal': (215.9, 355.6),
}
_BREAKS = {'continuous': '连续分节', 'evenPage': '偶数页分节', 'oddPage': '奇数页分节',
           'nextColumn': '下一栏分节', 'nextPage': '下一页分节'}
_NUMBER_FORMATS = {'decimal': '阿拉伯数字', 'upperRoman': '大写罗马数字', 'lowerRoman': '小写罗马数字',
                   'upperLetter': '大写字母', 'lowerLetter': '小写字母'}
_PAGE_FIELD = re.compile(r'\b(?:PAGE|NUMPAGES|SECTIONPAGES|PAGEREF)\b', re.I)


def _enabled(node):
    return node is not None and node.get(qn('w:val'), '1').lower() not in ('0', 'false', 'off')


def _distance(node, name):
    """Word stores paper and margin dimensions in twentieths of a point."""
    raw = node.get(qn('w:' + name), '') if node is not None else ''
    if re.fullmatch(r'-?\d{1,9}', raw):
        return round(int(raw) * 25.4 / 1440, 1)
    return None


def _measurement(value):
    return '—' if value is None else f'{value:g}'


def _paper(section):
    size = section.find(qn('w:pgSz'))
    width, height = _distance(size, 'w'), _distance(size, 'h')
    orientation = size.get(qn('w:orient'), 'portrait') if size is not None else ''
    direction = {'portrait': '纵向', 'landscape': '横向'}.get(orientation, '方向未指定')
    if width is None or height is None or min(width, height) <= 0:
        return '尺寸未指定', direction, None
    dimensions = tuple(sorted((width, height)))
    kind = next((label for label, pair in _SIZES.items()
                 if all(abs(x - y) <= 0.5 for x, y in zip(dimensions, pair, strict=False))), '自定义')
    if width != height and (width > height) != (orientation == 'landscape'):
        direction += '（与宽高不符）'
    return f'{kind} {width:g} × {height:g} mm', direction, dimensions


def _margins(section, mirrored):
    node = section.find(qn('w:pgMar'))
    keys = ['top', 'bottom', 'left', 'right']
    labels = ['上', '下', '内' if mirrored else '左', '外' if mirrored else '右']
    if _distance(node, 'gutter'):
        keys.append('gutter')
        labels.append('装订')
    values = [_distance(node, key) for key in keys]
    margins = ' · '.join(label + ' ' + _measurement(value) for label, value in zip(labels, values, strict=False))
    return (margins + ' mm') if any(value is not None for value in values) else '未指定'


def _numbering(section, first):
    numbers = section.find(qn('w:pgNumType'))
    start = numbers.get(qn('w:start')) if numbers is not None else None
    style = numbers.get(qn('w:fmt')) if numbers is not None else None
    label = '起始 ' + start[:18] if start else ('未指定起始值' if first else '续前节')
    if style:
        label += ' · ' + _NUMBER_FORMATS.get(style, '其他格式')
    if numbers is not None and numbers.get(qn('w:chapStyle')):
        label += ' · 带章节号'
    # Absence of a restart is the same setting, even though its effect on
    # the first section and on a later section is described differently.
    return label, dict(numbers.attrib) if numbers is not None else {}


def _definition_digest(root):
    # Revision/session ids differ even between visually identical copies.
    for node in root.iter():
        for name in tuple(node.attrib):
            local = name.rsplit('}', 1)[-1]
            if local.startswith('rsid') or local in ('paraId', 'textId'):
                del node.attrib[name]
    etree.cleanup_namespaces(root)
    return hashlib.sha256(etree.tostring(root)).digest()


class _Layout:
    def __init__(self, package):
        self.package = package
        self.budget = 16 * 1024 * 1024
        self.notes = []
        self.parts = {}
        self.inherited = {}
        self.document = self._target(self._relationships(PACKAGE_URI), RT.OFFICE_DOCUMENT)
        if not self.document:
            raise ValueError('未找到标准 DOCX 正文，请另存为 Word 文档再检查')
        self.links = self._relationships(self.document)
        settings = self._target(self.links, RT.SETTINGS)
        root = self._xml(settings) if settings else None
        self.even = root is not None and _enabled(root.find(qn('w:evenAndOddHeaders')))
        self.mirrored = root is not None and _enabled(root.find(qn('w:mirrorMargins')))

    def _notice(self, message):
        if message not in self.notes:
            self.notes.append(message)

    def _xml(self, part):
        info = self.package.getinfo(part.membername)
        self.budget -= info.file_size
        if info.file_size > 4 * 1024 * 1024 or self.budget < 0:
            raise ValueError('版式信息过大，请在 Word 中检查页眉页脚')
        return etree.fromstring(self.package.read(info), etree.XMLParser(**_XML_OPTIONS))

    def _relationships(self, source):
        try:
            self.package.getinfo(source.rels_uri.membername)
        except KeyError:
            return {}
        return {
            link.get('Id'): (link.get('Type'), PackURI.from_rel_ref(source.baseURI, link.get('Target')))
            for link in self._xml(source.rels_uri)
            if link.get('Target') and link.get('TargetMode', 'Internal') == 'Internal'
        }

    @staticmethod
    def _target(links, kind):
        return next((path for reltype, path in links.values() if reltype == kind), None)

    def _story(self, kind, rid):
        reltype, part = self.links.get(rid, (None, None))
        if reltype != (RT.HEADER if kind == 'header' else RT.FOOTER):
            raise ValueError('页眉或页脚引用无效，请检查原文档')
        if part in self.parts:
            return self.parts[part]
        root = self._xml(part)
        labels = []
        if any((node.text or '').strip() for node in root.iter(qn('w:t'))):
            labels.append('文字')
        if any(root.find('.//' + qn('w:' + tag)) is not None for tag in ('drawing', 'pict', 'object')):
            labels.append('图形')
            self._notice('页眉或页脚含图形，未核对图片内容和水印效果')
        if root.find('.//' + qn('w:tbl')) is not None:
            labels.append('表格')
        # Field codes can span multiple runs. Keep boundaries between fields.
        instructions = ''.join((node.text or '') if node.tag == qn('w:instrText') else ' '
                               for node in root.iter(qn('w:instrText'), qn('w:fldChar')))
        instructions += ' ' + ' '.join(node.get(qn('w:instr'), '') for node in root.iter(qn('w:fldSimple')))
        if _PAGE_FIELD.search(instructions):
            labels.append('页码域')
            self._notice('含页码或页数域，合并后请核对起始值和总页数')
        elif instructions.strip():
            labels.append('动态域')
            self._notice('含动态域，请在合并后核对实际显示内容')
        # Compare the definitions only. No header text, field code, or digest
        # is sent to the client or persisted in task history.
        value = ('、'.join(labels) or '空白定义', _definition_digest(root))
        self.parts[part] = value
        return value

    def _header_footer(self, section, kind, first_page):
        references = {ref.get(qn('w:type')): ref.get(qn('r:id'))
                      for ref in section.findall(qn('w:' + kind + 'Reference'))}
        labels, definitions = [], []
        for variant, label, active in (('default', '奇数页' if self.even else '常规', True), ('first', '首页', first_page),
                                       ('even', '偶数页', self.even)):
            key = kind, variant
            if variant in references:
                self.inherited[key] = references[variant]
            if not active:
                continue
            content, digest = self._story(kind, self.inherited[key]) if key in self.inherited else ('未设置', None)
            if variant not in references and digest:
                content = f'沿用前节（{content}）'
            labels.append(f'{label} {content}')
            definitions.append((variant, digest))
        distance = _distance(section.find(qn('w:pgMar')), kind)
        if distance is not None:
            labels.append(('距顶 ' if kind == 'header' else '距底 ') + f'{distance:g} mm')
        return ' · '.join(labels), (definitions, distance)

    def _section(self, element, first):
        size, orientation, dimensions = _paper(element)
        margins = _margins(element, self.mirrored)
        title = _enabled(element.find(qn('w:titlePg')))
        header, header_key = self._header_footer(element, 'header', title)
        footer, footer_key = self._header_footer(element, 'footer', title)
        numbering, number_key = _numbering(element, first)
        start = element.find(qn('w:type'))
        start_type = start.get(qn('w:val')) if start is not None else 'nextPage'
        if not dimensions or margins == '未指定' or '—' in margins:
            self._notice('部分纸张或页边距参数未写明，实际值由排版软件确定')
        if '宽高不符' in orientation:
            self._notice('纸张宽高与方向标记不一致，请核对排版预览')
        display = {
            'paper': f'{size} · {orientation}', 'margins': margins, 'header': header, 'footer': footer,
            'numbering': numbering, 'breakType': '' if first else _BREAKS.get(start_type, '其他分节'),
        }
        keys = {'纸张': dimensions, '方向': orientation, '页边距': margins, '页眉': header_key,
                '页脚': footer_key, '页码设置': number_key}
        return display, keys

    def sections(self):
        info = self.package.getinfo(self.document.membername)
        if info.file_size > 64 * 1024 * 1024:
            raise ValueError('正文 XML 过大，请在 Word 中检查分节设置')
        terminal = False
        count = 0
        # Keep the sectPr children intact until their parent is complete, then
        # discard paragraphs and tables as we go. Do not load a DOCX object.
        with self.package.open(info) as stream:
            for index, (_, element) in enumerate(etree.iterparse(stream, tag=(_P, _TBL, _SECT), **_XML_OPTIONS)):
                if index % 512 == 0:
                    checkpoint()
                parent = element.getparent()
                if element.tag == _SECT:
                    if parent is None or terminal:
                        raise ValueError('文档末节结构异常，请先核对原文件')
                    ancestors = [node.tag for node in element.iterancestors()]
                    if ancestors == [_BODY, qn('w:document')]:
                        terminal = True
                    elif ancestors != [_PPR, _P, _BODY, qn('w:document')]:
                        self._notice('修订或内容控件内有嵌套分节，未计入常规节')
                        continue
                    yield self._section(element, count == 0)
                    count += 1
                element.clear()
                while element.getprevious() is not None:
                    del parent[0]
        if not terminal:
            raise ValueError('未找到正文末节设置，无法确定合并模板')


def _inspect(source, template):
    before = signature(source)
    groups = []
    changes = []
    final = None
    count = 0
    truncated = False
    with ZipFile(source) as archive:
        layout = _Layout(archive)
        for count, (display, keys) in enumerate(layout.sections(), 1):
            display['changes'] = [label for label, value in keys.items() if template and template[label] != value]
            changes.extend(label for label in display['changes'] if label not in changes)
            if groups and final == keys and groups[-1]['layout'] == display:
                groups[-1]['last'] = count
            else:
                if len(groups) == 60:
                    truncated = True
                    groups.pop()
                groups.append({'first': count, 'last': count, 'layout': display})
            final = keys
        if count > 1:
            layout.notes.append('含多个节，保留的分节可能改变相邻内容的纸张、分页或页码')
        if truncated:
            layout.notes.append(f'已检查全部 {count} 节，仅列出前 59 组和末组')
    if signature(source) != before:
        raise ValueError('检查期间文件已改变，请重新检查')
    return {
        'signature': before, 'sectionCount': count, 'groups': groups, 'changes': changes, 'notes': layout.notes,
    }, final


def inspect_queue(files, ensure_file):
    """An unreadable first file must not silently promote a different template."""
    if not isinstance(files, (list, tuple)) or not files:
        raise ValueError('请先选择需要合并的 Word 文档')
    records = []
    template = None
    for index, item in enumerate(files, 1):
        checkpoint()
        path = item.get('path', '') if isinstance(item, dict) else str(item)
        record = {'index': index, 'path': path, 'fileName': Path(path).name if isinstance(path, str) else ''}
        try:
            source = ensure_file(path)
            details, final = _inspect(source, template)
            record.update(details)
            if index == 1:
                template = final
        except (TaskCancelled, MemoryError):
            raise
        except (BadZipFile, KeyError, etree.XMLSyntaxError, RuntimeError):
            record['error'] = '文档加密、结构损坏或缺少版式文件，请在 Word 中打开并另存为 DOCX'
        except (OSError, ValueError, TypeError) as exc:
            record['error'] = str(exc) or '无法读取文档，请检查路径与访问权限'
        except Exception:
            record['error'] = '无法解析这份文档的版式，请检查文件是否完整'
        records.append(record)
    return {'code': 0, 'msg': '版式检查完成', 'items': records}


def verify_queue(paths, expected):
    if not isinstance(expected, list) or len(paths) != len(expected):
        raise ValueError('文件队列已变化，请重新检查版式或清除检查')
    for index, (source, saved) in enumerate(zip(paths, expected, strict=False), 1):
        checkpoint()
        path = saved.get('path') if isinstance(saved, dict) else None
        if not isinstance(path, str) or not path or os.path.normcase(str(source)) != os.path.normcase(str(Path(path))):
            raise ValueError(f'第 {index} 份文档与检查顺序不符，请重新检查版式或清除检查')
        if signature(source) != saved.get('signature'):
            raise ValueError(f'第 {index} 份文档 {source.name} 已变化，请重新检查版式或清除检查')
