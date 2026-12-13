"""Recognize a PDF page using the same local model and grid as the OCR editor."""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

from api.core.context import TaskCancelled, checkpoint
from api.core.ocr_pdf import recognize_page
from api.core.ocr_runtime import OcrUnavailable
from api.core.ocr_table import TableDataError, reconstruct_table


@dataclass
class ScannedPage:
    # Only successful grids carry text, and only as far as the worksheet writer.
    rows: list = field(default_factory=list, repr=False)
    pending: list = field(default_factory=list)
    rotation: int | None = None
    unplaced: int = 0
    has_text: bool = False
    failure: str = ''


def local_recognizer():
    """Fail once, before rendering, if the shared off-line engine is unavailable."""
    from api.ocr import OcrMixin

    checkpoint()
    OcrMixin._get_ocr_engine()
    return OcrMixin._recognize_oriented


def _repeated_columns(rows):
    # OCR can turn a paragraph into a one-column matrix. Require two columns
    # with actual letters or digits at the same positions in two nearby rows.
    recent = deque(maxlen=2)
    for row in rows:
        filled = {col for col, value in enumerate(row) if any(ch.isalnum() for ch in value)}
        if len(filled) >= 2 and any(len(filled & earlier) >= 2 for earlier in recent):
            return True
        recent.append(filled)
    return False


def read_scan(doc, number, recognize, *, max_chars, max_cells, max_columns):
    """Do not consult the text layer. A page number or watermark can mask a scan."""
    checkpoint()
    try:
        page = doc.load_page(number - 1)
        rect = page.rect
        area = rect.get_area()
        if min(rect.width, rect.height) <= 0 or not math.isfinite(area) or area <= 0:
            return ScannedPage(failure='页面尺寸无效，请核对原页')
        # Same bounds as PDF to Word, including the temporary orientation copies.
        dpi = min(220, 72 * 4096 / max(rect.width, rect.height), 72 * math.sqrt(8_000_000 / area))
        item = recognize_page(page, dpi, {'autoRotate': True, 'confidenceThreshold': 0.8}, recognize)
        checkpoint()
        return _scanned_grid(item, max_chars, max_cells, max_columns)
    except (TaskCancelled, MemoryError, OcrUnavailable, TableDataError):
        raise
    except ImportError:
        raise OcrUnavailable('本机缺少扫描识别组件，请修复包含离线 OCR 的完整安装包') from None
    except Exception:
        # Never copy raw engine errors, which may include recognized text.
        return ScannedPage(failure='无法读取页面图像或完成本机 OCR，请核对原页后单独重试')


def _scanned_grid(item, max_chars, max_cells, max_columns):
    lines = item['lines']
    result = ScannedPage(rotation=item['rotation'], has_text=bool(lines))
    if not lines:
        return result
    if len(lines) > max_cells or sum(len(line['text']) for line in lines) > max_chars:
        raise TableDataError(f'识别结果超过 {max_cells:,} 个片段或 {max_chars:,} 个字符，请裁剪表格区域后识别')
    try:
        grid = reconstruct_table(item, 0, max_columns=max_columns, max_cells=max_cells)
    except TableDataError:
        raise TableDataError(f'识别网格超过 {max_cells:,} 个格位或 {max_columns} 列，请改用“表格 OCR”调整列容差') from None
    result.unplaced = grid['unplaced']
    if _repeated_columns(grid['rows']):
        result.rows = grid['rows']
        result.pending = grid['pendingCells']
    return result
