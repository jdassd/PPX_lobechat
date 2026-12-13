"""Validate the selected list before collecting or advancing a browser session."""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass

from api.core.web_tables import has_values


def public_error(value):
    """Keep detail URLs, query parameters and browser call traces out of task summaries."""
    message = str(value or '').split('Call log:', 1)[0].strip()
    return re.sub(r'https?://[^\s"\'<>]+', '（网页地址已省略）', message, flags=re.IGNORECASE)


def _digest(value):
    blob = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


@dataclass
class ListSnapshot:
    url: str
    blocks: list
    sample: list
    content: str
    revision: str


def read_list(page, config, extract):
    """Keep the selected columns, visible order and source together in the sample."""
    container = (config.get('container') or '').strip()
    fields = config.get('fields') or []
    url = page.url
    blocks = page.query_selector_all(container) if container else [page]
    if not blocks:
        raise ValueError('列表选择器未命中，请检查登录状态和页面结构')
    sample = [extract(block, fields) for block in blocks[:10]]
    # Pinned rows may be identical on every page. Sample a bounded number of
    # additional positions without expanding the preview or triggering detail visits.
    tail = []
    if len(blocks) > 10:
        positions = {10, (10 + len(blocks)) // 2, len(blocks) - 1}
        tail = [extract(blocks[index], fields) for index in sorted(positions)]
    if page.url != url:
        raise ValueError('读取期间页面已切换，请等列表加载完成后重新验证样本')
    content = _digest([sample, len(blocks), tail] if tail else sample)
    revision = _digest([url, container, fields, config.get('detail'), config.get('pagination', {}).get('selector'),
                        len(blocks), content])
    return ListSnapshot(url, blocks, sample, content, revision)


def next_page(page, config, previous, read, stopping):
    """Handle a disabled last page and wait for the new list to settle after a click."""
    pagination = config['pagination']
    button = page.query_selector(pagination['selector'])
    if not button or not button.is_visible() or not button.is_enabled():
        return None
    if button.get_attribute('disabled') is not None or (button.get_attribute('aria-disabled') or '').lower() == 'true':
        return None
    latest = read()
    if latest.revision != previous.revision:
        raise ValueError('采集期间当前列表已变化，已保留采集结果，请核对后再继续')
    if stopping():
        return None
    button.click()
    delay = int(pagination.get('waitMs', 1000))
    earliest = time.monotonic() + max(0, delay) / 1000
    deadline = earliest + 8
    candidate = None
    while not stopping() and time.monotonic() < deadline:
        page.wait_for_timeout(200)
        if time.monotonic() < earliest:
            continue
        try:
            current = read()
        except Exception:
            if page.is_closed():
                raise
            candidate = None
            continue
        if current.content == previous.content or not has_values(current.sample):
            candidate = None
            continue
        if current.revision == candidate:
            return current
        candidate = current.revision
    if not stopping():
        raise ValueError('未检测到稳定的新列表，已停止翻页，避免重复采集。请核对下一页按钮和等待时间')
    return None
