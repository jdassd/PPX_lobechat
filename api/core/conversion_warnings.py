"""Shared warning display for initial and resumed conversion results."""
from __future__ import annotations


def warning_text(warning):
    if isinstance(warning, str):
        return warning.strip()
    if not isinstance(warning, dict):
        return ''
    messages = warning.get('messages')
    if not isinstance(messages, dict):
        messages = {}
    for value in (messages.get('zhCN'), warning.get('message'), messages.get('enUS'), warning.get('code')):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ''


def conversion_warnings(outputs):
    warnings = {}
    for item in outputs:
        values = item.get('warnings') if isinstance(item, dict) else None
        for value in values if isinstance(values, list) else (values,):
            text = warning_text(value)
            if text:
                warnings[text] = None
    return list(warnings)


def conversion_review(outputs):
    """Count affected documents, not pages, across the published results."""
    workbooks = documents = 0
    for item in outputs:
        if not isinstance(item, dict) or not item.get('ocrFailedPages'):
            continue
        if item.get('pdfExcelMode') == 'ocr':
            workbooks += 1
        if item.get('pdfWordMode') == 'ocr':
            documents += 1
    return {'workbooksWithFailedPages': workbooks, 'documentsWithFailedPages': documents}


def conversion_review_message(summary):
    workbooks = summary.get('workbooksWithFailedPages')
    documents = summary.get('documentsWithFailedPages')
    message = ''
    if workbooks:
        message += f'，{workbooks} 份工作簿含识别失败的页面，请查看提取记录'
    if documents:
        message += f'，{documents} 份 Word 文档有页面识别失败，已保留整页图片'
    return message
