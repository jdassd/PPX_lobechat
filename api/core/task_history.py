"""Stream selected task snapshots without tying export scope to UI pagination."""
from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from api.core.outputs import atomic_output
from api.operations import OPERATIONS

_SUMMARY = ('任务ID', '名称', '方法', '状态', '开始时间', '耗时秒', '消息', '输出路径',
            '重试来源任务ID', '接力来源任务ID', '接力来源文件')
_ITEMS = ('任务ID', '任务名称', '方法', '任务状态', '记录粒度', '输入项', '逐项状态', '失败原因或说明',
          '确认输出路径', '开始时间')
_SUFFIXES = {'json': 'json', 'csv': 'csv', 'csv-items': 'items.csv'}


def _cell(value):
    text = str(value if value is not None else '')
    if text.lstrip(' \t\r\n\ufeff').startswith(('=', '+', '-', '@', '＝', '＋', '－', '＠')):
        return "'" + text
    return text


def _timestamp(value):
    if not value:
        return ''
    return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec='seconds')


def _paths(items, key='path'):
    for item in items or ():
        path = item.get(key) if isinstance(item, dict) else item
        if isinstance(path, str) and path:
            yield path


def _task_row(task, label):
    start, end = task.get('startedAt'), task.get('endedAt')
    origins = task.get('inputOrigins') or []
    return (task['id'], label, task['method'], task['status'], _timestamp(start or task.get('createdAt')),
            f'{max(0, end - start):.2f}' if start and end else '', task.get('message'),
            ' | '.join(_paths(task.get('outputs'))), task.get('retryOf'),
            ' | '.join(_paths(origins, 'sourceTaskId')), ' | '.join(_paths(origins, 'inputPath')))


def _item_rows(task, label):
    prefix = (task['id'], label, task['method'], task['status'])
    start = _timestamp(task.get('startedAt') or task.get('createdAt'))
    result = task.get('result') if isinstance(task.get('result'), dict) else {}
    items = task.get('itemResults') or result.get('itemResults') or []
    if not items and isinstance(result.get('failures'), list):
        for failure in result['failures']:
            if not isinstance(failure, dict):
                continue
            yield (*prefix, '失败记录', failure.get('input') or failure.get('path') or '未记录', 'failed',
                   failure.get('message') or failure.get('error'), '未记录', start)
    if not items:
        # Older records often have a list of files without a deterministic
        # input-to-output mapping. Keep the task and mark its granularity.
        yield (*prefix, '任务摘要', '未记录逐项对应关系', task['status'], task.get('message'),
               ' | '.join(_paths(task.get('outputs'))) or '未记录', start)
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        outputs = list(_paths(item.get('outputs') or item.get('outputAssets')))
        for path in outputs or ['未记录']:
            yield (*prefix, '逐项明细', item.get('input'), item.get('status'),
                   item.get('message') or item.get('error'), path, start)


def _json_record(task, descriptor):
    record = dict(task)
    if descriptor:
        record.update(tool=descriptor.tool, feature=descriptor.feature, label=descriptor.label)
    for field in ('startedAt', 'endedAt'):
        value = record.get(field)
        if not value and field == 'startedAt':
            value = task.get('createdAt')
        record[field] = round(value * 1000) if value else None
    record['output'] = next(_paths(task.get('outputs')), '')
    return record


def _export_root(directory):
    root = Path(directory or '').expanduser()
    if not directory or not root.is_absolute() or not root.is_dir():
        raise ValueError('请选择现有的导出目录')
    return root


def export_history(directory, format_name, tasks, filters, stats):
    if format_name not in _SUFFIXES:
        raise ValueError('请选择 JSON、CSV 表格摘要或逐文件明细')
    root = _export_root(directory)
    now = datetime.now().astimezone()
    path = root / f'ppx-tasks-{now:%Y-%m-%d}.{_SUFFIXES[format_name]}'
    rows = 0
    with atomic_output(path) as (temporary, final):
        if format_name == 'json':
            with temporary.open('w', encoding='utf-8') as stream:
                metadata = {'exportedAt': now.isoformat(), 'schemaVersion': 2, 'filters': filters, 'stats': stats}
                stream.write(json.dumps(metadata, ensure_ascii=False)[:-1] + ', "tasks": [\n')
                for task in tasks:
                    if rows:
                        stream.write(',\n')
                    json.dump(_json_record(task, OPERATIONS.get(task['method'])), stream, ensure_ascii=False)
                    rows += 1
                stream.write('\n]}\n')
        else:
            details = format_name == 'csv-items'
            with temporary.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
                writer.writerow(_ITEMS if details else _SUMMARY)
                for task in tasks:
                    descriptor = OPERATIONS.get(task['method'])
                    label = descriptor.label if descriptor else task['method']
                    records = _item_rows(task, label) if details else [_task_row(task, label)]
                    for row in records:
                        writer.writerow([_cell(value) for value in row])
                        rows += 1
    return {'output': str(final), 'taskCount': len(tasks), 'rowCount': rows}


def _workflow_rows(run, details):
    prefix = (run['id'], run.get('workflowName') or run.get('workflowId'), run.get('trigger'), run.get('status'),
              _timestamp(run.get('startedAt')), _timestamp(run.get('endedAt')))
    steps = run.get('steps') or []
    if not details:
        issues = ' | '.join(f"{step.get('name')}: {step.get('message') or step.get('status')}"
                            for step in steps if step.get('status') not in {'success', 'skipped'})
        yield (*prefix, len(steps), issues, run.get('resumeOfRunId'))
        return
    for step in steps or [{}]:
        result = step.get('result') or {}
        yield (*prefix, step.get('id'), step.get('name'), step.get('method'), step.get('status'),
               step.get('attemptCount'), '是' if step.get('reused') else '否', step.get('message'),
               ' | '.join(_paths(result.get('outputAssets'))) if isinstance(result, dict) else '')


def export_workflow_runs(directory, format_name, runs):
    if format_name not in _SUFFIXES:
        raise ValueError('请选择 JSON、CSV 运行摘要或逐步明细')
    now = datetime.now().astimezone()
    path = _export_root(directory) / f'ppx-workflow-runs-{now:%Y-%m-%d}.{_SUFFIXES[format_name]}'
    rows = 0
    with atomic_output(path) as (temporary, final):
        if format_name == 'json':
            with temporary.open('w', encoding='utf-8') as stream:
                json.dump({'type': 'ppx-workflow-runs', 'schemaVersion': 1, 'exportedAt': now.isoformat(), 'runs': runs},
                          stream, ensure_ascii=False, indent=2)
            rows = len(runs)
        else:
            details = format_name == 'csv-items'
            headers = ('运行ID', '工作流', '触发来源', '运行状态', '开始时间', '结束时间')
            fields = (('步骤ID', '步骤名称', '操作', '步骤状态', '尝试次数', '沿用上次结果', '说明', '输出路径')
                      if details else ('步骤数', '异常步骤', '续跑来源ID'))
            with temporary.open('w', encoding='utf-8-sig', newline='') as stream:
                writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
                writer.writerow(headers + fields)
                for run in runs:
                    for row in _workflow_rows(run, details):
                        writer.writerow([_cell(value) for value in row])
                        rows += 1
    return {'output': str(final), 'runCount': len(runs), 'rowCount': rows}
