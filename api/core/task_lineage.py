"""History links and the files eligible for a subsequent operation."""
from __future__ import annotations

import re
from datetime import date

_INTERNAL = re.compile(r'(?:^|[/\\])\.ppx_(?:recycle|history)(?:[/\\]|$)', re.IGNORECASE)


def recorded_time(value):
    """Native records use seconds. Some older desktop exports contain milliseconds or text."""
    if isinstance(value, bool):
        return None
    try:
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        date.fromtimestamp(timestamp)
        return timestamp
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def recorded_files(*groups, include_internal=False):
    """Keep first publication order and the file version captured at publication."""
    assets = {}
    for group in groups:
        if not isinstance(group, (list, tuple)):
            continue
        for item in group:
            path = item.get('path') if isinstance(item, dict) else None
            if not isinstance(path, str) or not path or (not include_internal and _INTERNAL.search(path)):
                continue
            previous = assets.get(path)
            if previous and previous.get('modified') is not None:
                item = {**item, 'size': previous.get('size'), 'modified': previous['modified']}
            assets[path] = item
    return list(assets.values())


def link_retries(tasks, order):
    """Link parents before children even if clocks changed or a backup reordered records."""
    roots, latest = {}, {}
    for task_id in reversed(order):
        current, chain, visited = task_id, [], set()
        while current not in roots:
            if current in visited:
                for identity in chain:
                    tasks[identity]['retryable'] = False
                break
            visited.add(current)
            chain.append(current)
            task = tasks[current]
            parent = task.get('retryOf')
            if not isinstance(parent, str) or parent not in tasks or tasks[parent].get('method') != task.get('method'):
                break
            current = parent
        root = roots.get(current, current)
        for identity in reversed(chain):
            if root in latest:
                tasks[latest[root]]['retriedBy'] = identity
            roots[identity] = root
            latest[root] = identity


def retained_retry_links(tasks, removed):
    """Keep ancestors blocked and jump past cleared rows to the next retained retry."""
    for task in tasks.values():
        target = task.get('retriedBy')
        if task['id'] in removed or not isinstance(target, str) or target not in removed:
            continue
        visited = set()
        while target in removed and target not in visited:
            visited.add(target)
            target = tasks[target].get('retriedBy')
            if not isinstance(target, str):
                break
        # If every later attempt was cleared, retain the original missing link.
        # This tombstone stops a restart from making a second retry possible.
        if (not isinstance(target, str) or target in removed or target not in tasks
                or tasks[target].get('method') != task.get('method') or target == task['id']):
            target = task['retriedBy']
        yield {**task, 'retriedBy': target}


def successor(tasks, task):
    """Return only a retained leaf. A cleaned-up retry must not re-enable its parent."""
    seen = {task['id']}
    while task.get('retriedBy'):
        next_id = task['retriedBy']
        if not isinstance(next_id, str) or next_id not in tasks or next_id in seen:
            return ''
        seen.add(next_id)
        task = tasks[next_id]
    return task['id'] if len(seen) > 1 else ''
