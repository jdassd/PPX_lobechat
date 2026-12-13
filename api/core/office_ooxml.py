"""Inspect local Office packages before LibreOffice paginates them."""
from __future__ import annotations

import zlib
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from docx.opc.packuri import PACKAGE_URI, PackURI
from lxml import etree

from api.core.context import checkpoint

_SHAPE_NS = 'http://schemas.microsoft.com/office/word/2010/wordprocessingShape'
_WORD_NS = ('http://schemas.openxmlformats.org/wordprocessingml/2006/main',
            'http://purl.oclc.org/ooxml/wordprocessingml/main')
_XML_OPTIONS = dict(resolve_entities=False, load_dtd=False, no_network=True, huge_tree=False)
_RESAVE = '请在 WPS 或 Office 中检查原件，另存为可正常打开的副本后重试'


@dataclass(frozen=True)
class DocxCheck:
    normalize: bool
    has_text: bool


def _document_part(package: ZipFile):
    """Follow only the package's internal main-part relationship, never an external path."""
    info = package.getinfo('_rels/.rels')
    if info.file_size > 4 * 1024 * 1024:
        raise ValueError(f'DOCX 的文档关系过大。{_RESAVE}')
    root = etree.fromstring(package.read(info), etree.XMLParser(**_XML_OPTIONS))
    targets = [link.get('Target') for link in root
               if (link.get('Type') or '').endswith('/officeDocument')
               and link.get('TargetMode', 'Internal') == 'Internal' and link.get('Target')]
    if len(targets) != 1:
        raise ValueError(f'未能确定 DOCX 的正文位置。{_RESAVE}')
    document = PackURI.from_rel_ref(PACKAGE_URI.baseURI, targets[0])
    return package.getinfo(document.membername)


def _docx_check(package: ZipFile) -> DocxCheck:
    # FlyingMouse's office-convert.js documents an exit-0 truncation when
    # exporting WPS documents with Office Math and cross-reference fields.
    # A plain Word file often declares the wps shape namespace too.
    wps = shape = body = has_text = False
    formulas = fields = 0
    with package.open(_document_part(package)) as stream:
        events = etree.iterparse(stream, events=('start-ns', 'end'), **_XML_OPTIONS)
        for index, (event, node) in enumerate(events):
            if index % 1024 == 0:
                checkpoint()
            if event == 'start-ns':
                prefix, uri = node
                if prefix == 'wps' and uri == _SHAPE_NS:
                    shape = True
                elif prefix == 'wps' or 'wpsCustomData' in (prefix or '') or 'wpsCustomData' in (uri or ''):
                    wps = True
                continue
            parent = node.getparent()
            namespace, _, name = node.tag.rpartition('}')
            if name == 'w14' and node.prefix == 'wps':
                wps = True
            if name == 'oMath':
                formulas += 1
            if namespace[1:] in _WORD_NS:
                if name == 'fldChar':
                    fields += 1
                elif name == 't' and (node.text or '').strip():
                    has_text = True
                elif (name == 'body' and parent is not None and parent.getparent() is None
                      and parent.tag == namespace + '}document'):
                    body = True
            # Bound memory even for large tables and long OOXML documents.
            node.clear()
            while parent is not None and node.getprevious() is not None:
                del parent[0]
    if not body:
        raise ValueError(f'没有找到 DOCX 的正文结构。{_RESAVE}')
    threshold = 1 if shape else 5
    return DocxCheck(wps or (formulas >= threshold and fields >= threshold), has_text)


def inspect_package(source: Path) -> DocxCheck | None:
    """Do not silently discard damaged media or recalculate an untrusted checksum."""
    extension = source.suffix.lower()
    if extension not in {'.docx', '.xlsx', '.xlsm', '.pptx'}:
        return None
    try:
        with ZipFile(source) as package:
            for part in package.infolist():
                checkpoint()
                if part.flag_bits & 1:
                    raise ValueError(f'无法直接排版加密的 Office 文档。{_RESAVE}')
                if not part.CRC and part.file_size:
                    # A zero CRC can be valid. Read only these suspect entries
                    # to EOF, letting the ZIP reader verify their actual bytes.
                    try:
                        with package.open(part) as stream:
                            while stream.read(256 * 1024):
                                checkpoint()
                    except (BadZipFile, EOFError, zlib.error) as exc:
                        raise ValueError(f'{extension[1:].upper()} 中有部件未通过 CRC 校验，可能已损坏。{_RESAVE}') from exc
            if extension == '.docx':
                return _docx_check(package)
    except (BadZipFile, EOFError, KeyError, NotImplementedError, etree.XMLSyntaxError, zlib.error) as exc:
        raise ValueError(f'{extension[1:].upper()} 的文档结构或内容校验失败，也可能需要打开密码。{_RESAVE}') from exc
    return None
