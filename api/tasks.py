#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Persistent local task queue used by the desktop workbench."""
from __future__ import annotations

import os
import re
import threading
import time
import uuid
from collections import deque
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Tuple

from api.core.context import TaskCancelled, TaskContext, task_context
from api.core.input_origins import (
    current_origins,
    inspect_output,
    origin_versions,
    path_identity,
    primary_paths,
    retry_origins,
    validate_origins,
)
from api.core.store import StateStore
from api.core.task_chain import ChainPlanner
from api.core.task_history import export_history
from api.core.task_lineage import link_retries, recorded_files, recorded_time, retained_retry_links, successor
from api.core.task_retry import failed_input_paths, prepare_retry, retry_issue, task_item_results
from api.core.worker import ISOLATED_PREFIXES, run_in_worker
from api.core.workflow_resume import relative_workdir
from api.operations import OPERATIONS, execute_operation
from api.utils.error_handler import api_error, api_success
from pyapp.config.config import Config

# The operation catalogue is the queue allowlist. Workflow execution has
# its own narrower, explicit list in api.workflow.
TRACKED_METHODS = frozenset(OPERATIONS)
_SENSITIVE_KEY = re.compile(r'(password|passwd|secret|token|cookie|authorization|api[_-]?key|redactText|reviewedPages)', re.I)
_MAX_TASKS = 1000
_MAX_STRING = 200_000
_TASK_STATUSES = ('queued', 'running', 'canceling', 'success', 'partial', 'failed', 'interrupted', 'canceled')
_TERMINAL_STATUSES = {'success', 'partial', 'failed', 'interrupted', 'canceled'}
_OUTPUT_KEYS = ('output', 'outputPath', 'outputDir', 'path', 'archive', 'file')
_OUTPUT_LIST_KEYS = ('outputs', 'files', 'created', 'items')


def _task_output_assets(result: Any) -> List[Dict[str, Any]]:
    """Reconstruct legacy paths without querying disks or inventing publication versions."""
    assets = {}

    def add(value, field='', directory=False):
        if isinstance(value, dict):
            for key in _OUTPUT_KEYS:
                if key in value:
                    add(value[key], key, value.get('kind') == 'directory')
            return
        if isinstance(value, (list, tuple)):
            for item in value[:200]:
                add(item, field)
            return
        if not isinstance(value, (str, os.PathLike)):
            return
        raw = os.fspath(value)
        if not isinstance(raw, str):
            return
        raw = raw.strip()
        if not raw or len(raw) > 4096 or any(c in raw for c in '\x00\n\r') or '://' in raw:
            return
        # Older entries may contain free-form text under "output". Only a
        # path with separators, or a filename in a declared path field, counts.
        if not any(slash in raw for slash in ('/', '\\')) and not (
                field in {'file', 'files', 'path', 'outputPath', 'archive'} and Path(raw).suffix):
            return
        identity = os.path.normcase(os.path.normpath(raw))
        folder = directory or field == 'outputDir' or raw.endswith(('/', '\\'))
        assets.setdefault(identity, {
            'path': raw, 'name': raw.rstrip('/\\').replace('\\', '/').rsplit('/', 1)[-1] or raw,
            'kind': 'directory' if folder else 'file', 'unverified': True,
        })

    if isinstance(result, dict):
        for key in _OUTPUT_KEYS + _OUTPUT_LIST_KEYS:
            if key in result:
                add(result[key], key)
    return list(assets.values())


def _task_diagnosis(task: Dict[str, Any]) -> Dict[str, str] | None:
    status = str(task.get('status') or '')
    if status not in {'partial', 'failed', 'interrupted', 'canceled'}:
        return None
    if task.get('retriedBy'):
        suggestion = ('请查看最新重试记录，避免重复处理已完成的文件。' if task.get('latestRetryId')
                      else '后续重试记录已清理，请先核对已生成的文件。')
        return {'category': 'manual', 'title': '这次任务已重试', 'suggestion': suggestion}
    blocked = retry_issue(task)
    if blocked:
        return {'category': 'manual', 'title': '请在原工具核对后继续', 'suggestion': blocked}
    if status == 'partial':
        return {'category': 'partial', 'title': '部分项目未完成', 'suggestion': '请查看逐项记录。有完整输入清单的批量操作会跳过已完成项。'}
    message = str(task.get('message') or '')
    lowered = message.lower()
    if status == 'interrupted':
        return {
            'category': 'interrupted',
            'title': '任务被应用退出中断',
            'suggestion': '确认输入文件仍在原位置后直接重试；任务会以新记录重新进入队列。',
        }
    if status == 'canceled':
        return {
            'category': 'canceled',
            'title': '任务已取消',
            'suggestion': '取消可能留下部分输出，请先检查结果目录，再决定是否重试。',
        }
    rules = (
        (
            'dependency',
            '缺少处理组件',
            ('ffmpeg', 'ffprobe', 'libreoffice', 'rapidocr', 'playwright', 'chromium', '组件未安装', 'not installed'),
            '前往模块中心重新检测依赖，按提示安装或修复后再重试。',
        ),
        (
            'storage',
            '磁盘空间不足',
            ('no space left', 'disk full', '磁盘空间', '空间不足'),
            '释放输出磁盘空间，或在工具页面改用其他输出目录后重新提交。',
        ),
        (
            'permission',
            '没有文件访问权限',
            ('permission denied', 'access denied', '拒绝访问', '没有权限', '权限不足'),
            '检查源文件和输出目录权限，关闭可能占用文件的程序后重试。',
        ),
        (
            'missing-input',
            '源文件或目录已不存在',
            ('no such file', 'not found', '文件不存在', '目录不存在', '找不到文件'),
            '返回原工具重新选择仍然存在的输入文件或目录。',
        ),
        (
            'timeout',
            '处理超时',
            ('timeout', 'timed out', '超时'),
            '减少单次文件数量或文件体积，确认依赖组件可用后再重试。',
        ),
        (
            'input',
            '输入参数或文件格式不符合要求',
            ('invalid', 'json', '参数', '格式错误', '不支持的文件格式', '密码错误'),
            '打开原工具检查文件格式与参数，再重新提交任务。',
        ),
    )
    for category, title, patterns, suggestion in rules:
        if any(pattern in lowered for pattern in patterns):
            return {'category': category, 'title': title, 'suggestion': suggestion}
    return {
        'category': 'unknown',
        'title': '处理未完成',
        'suggestion': '展开错误信息核对输入；如果问题持续，可在维护中心导出隐私安全的诊断报告。',
    }


def _json_safe(value: Any, key: str = '', depth: int = 0, *, conversion=False) -> Tuple[Any, bool]:
    """Return a JSON-safe value plus whether it can be safely retried."""
    if key and _SENSITIVE_KEY.search(key):
        # Empty defaults such as an optional archive password carry no secret and
        # must not turn an otherwise recoverable batch task into a dead end.
        if value is None or value == '' or value is False or value == [] or value == {} or value == ():
            return value, True
        return '[REDACTED]', False
    if depth > 12:
        return '[DEPTH_LIMIT]', False
    if value is None or isinstance(value, (bool, int, float)):
        return value, True
    if isinstance(value, str):
        if len(value) > _MAX_STRING:
            return value[:_MAX_STRING] + '\n[TRUNCATED]', False
        return value, True
    if isinstance(value, Path):
        return str(value), True
    if isinstance(value, (list, tuple)):
        output: List[Any] = []
        retryable = True
        for item in value:
            safe, item_retryable = _json_safe(item, depth=depth + 1, conversion=conversion)
            output.append(safe)
            retryable = retryable and item_retryable
        return output, retryable
    if isinstance(value, dict):
        output: Dict[str, Any] = {}
        retryable = True
        for raw_key, item in value.items():
            item_key = str(raw_key)
            # A full filename in the target map is not a field name. Limit
            # the exception to short format identifiers on this one operation.
            format_entry = (conversion and key == 'targets' and isinstance(item, str)
                            and re.fullmatch(r'\.?[A-Za-z0-9]{1,12}', item)
                            and re.match(r'^(?:[A-Za-z]:[\\/]|/|\\\\)', item_key))
            safe, item_retryable = _json_safe(item, '' if format_entry else item_key, depth + 1,
                                               conversion=conversion)
            output[item_key] = safe
            retryable = retryable and item_retryable
        return output, retryable
    return str(value), False



def _task_assets(task):
    if task.get('method') == 'file_batch_delete':
        # Recycled files are managed by a restore manifest, not user outputs.
        return []
    result = task.get('result') if isinstance(task.get('result'), dict) else {}
    assets = result.get('outputAssets')
    if assets is None:
        assets = _task_output_assets(result) if task.get('schemaVersion', 1) < 3 else []
    return recorded_files(task.get('outputs') or [], assets)



def _safe_arguments(method, args):
    # Corrected OCR rows belong to the open editor. They can contain the full
    # scanned document and must not be copied into a retry or history export.
    if method == 'ocr_table' and args and isinstance(args[0], dict) and args[0].get('tables') is not None:
        safe, _ = _json_safe([{**args[0], 'tables': '[REDACTED]'}, *args[1:]])
        return safe, False
    return _json_safe(args, conversion=method == 'format_center_convert')


def _history_result(method, args, result):
    """Keep durable output metadata without duplicating document text or collected rows."""
    if method == 'workflow_run' and isinstance(result, dict):
        # Step outputs already live in the workflow history. A second copy
        # of the runtime context would also bypass its private-field handling.
        summary = {key: value for key, value in result.items() if key not in {'context', 'run'}}
        if isinstance(result.get('run'), dict):
            summary['run'] = {key: value for key, value in result['run'].items() if key not in {'steps', '_activeStep'}}
        return summary
    if method == 'webauto_collect' and isinstance(result, dict) and result.get('resultId'):
        return {key: value for key, value in result.items() if key != 'rows'}
    if method not in {'ocr_image', 'ocr_pdf', 'ocr_table'} or not isinstance(result, dict):
        return result
    params = args[0] if isinstance(args, list) and args and isinstance(args[0], dict) else {}
    reviewed = params.get('tables') is not None if method == 'ocr_table' else bool(params.get('reviewedPages'))
    if not reviewed:
        return result
    private = {'lines', 'text', 'preview', 'pages', 'content', 'tables', 'reviewedPages', 'rows'}
    return {key: value for key, value in result.items() if key not in private or isinstance(value, (int, float))}


def legacy_task_record(record):
    """Convert a browser history entry without executing or enqueueing it."""
    if not isinstance(record, dict) or not isinstance(record.get('method'), str) or record['method'] not in TRACKED_METHODS:
        return None
    identity = str(record.get('id') or '')
    if not identity:
        return None
    safe, retryable = _json_safe({**record, 'args': []})
    status = safe.get('status')
    if not isinstance(status, str) or status not in _TERMINAL_STATUSES:
        status = 'interrupted'
    timestamp = recorded_time(safe.get('startedAt') or safe.get('createdAt')) or time.time()
    args = record.get('args') or []
    if not isinstance(args, list):
        args, retryable = [], False
    args, safe_to_repeat = _safe_arguments(safe['method'], args)
    legacy_result = _history_result(safe['method'], args, safe.get('result'))
    if not isinstance(legacy_result, dict):
        legacy_result = {'outputAssets': safe.get('outputs') or []}
    elif 'outputAssets' not in legacy_result:
        legacy_result['outputAssets'] = _task_output_assets(legacy_result)
    return {
        'id': identity, 'schemaVersion': 3, 'method': safe['method'], 'status': status,
        'args': args, 'retryable': bool(args and retryable and safe_to_repeat and safe.get('retryable', True)),
        'createdAt': timestamp, 'startedAt': timestamp, 'endedAt': timestamp,
        'message': safe.get('message') or '从旧版迁移的处理记录', 'progress': 100,
        'result': legacy_result,
    }


class TaskMixin:
    """A single-worker, persistent queue with pause, cancel and retry APIs."""

    _task_boot_lock = threading.Lock()

    def _tasks_ensure(self) -> None:
        if getattr(self, '_task_ready', False):
            return
        with self._task_boot_lock:
            if getattr(self, '_task_ready', False):
                return
            task_dir = Path(Config.appDataDir) / 'tasks'
            task_dir.mkdir(parents=True, exist_ok=True)
            self._task_store_path = task_dir / 'history.json'
            self._task_store = StateStore(Config.appDataDir)
            self._task_lock = threading.RLock()
            self._task_condition = threading.Condition(self._task_lock)
            self._task_items: Dict[str, Dict[str, Any]] = {}
            self._task_order: List[str] = []
            self._task_queue = deque()
            self._task_queue_version = 0
            self._task_runtime_args: Dict[str, Tuple[List[Any], dict]] = {}
            self._task_cancel_events = {}
            self._task_paused = False
            self._task_stopping = False
            self._task_load_locked()
            self._task_worker_thread = threading.Thread(target=self._task_worker, name='ppx-task-worker', daemon=True)
            self._task_ready = True
            self._task_worker_thread.start()

    def _task_load_locked(self) -> None:
        payload = self._task_store.load('tasks', self._task_store_path, {'schemaVersion': 3, 'tasks': [], 'paused': False})
        items = payload.get('tasks', [])
        self._task_paused = bool(payload.get('paused'))
        if not isinstance(items, list):
            items = []
        interrupted = []
        for item in items:
            if not isinstance(item, dict) or not item.get('id'):
                continue
            task = dict(item)
            task['id'] = str(item['id'])
            if task['id'] in self._task_items:
                continue
            for key in ('createdAt', 'startedAt', 'endedAt'):
                task[key] = recorded_time(task.get(key))
            if not isinstance(task.get('schemaVersion'), int):
                task['schemaVersion'] = 1
            if not isinstance(task.get('method'), str) or not task.get('method'):
                task.update(method='unknown', retryable=False)
            if task.get('status') not in _TASK_STATUSES:
                task.update(status='interrupted', retryable=False, message='旧任务缺少可识别的完成状态')
            if not isinstance(task.get('args'), list):
                task.update(args=[], retryable=False)
            for key in ('inputItems', 'itemResults', 'inputOrigins', 'inputOriginWarnings', 'outputs'):
                if key in task and not isinstance(task[key], list):
                    task[key] = []
                    task['retryable'] = False
            if any(not isinstance(value, str) for value in task.get('inputItems', [])):
                task.update(inputItems=[], retryable=False)
            if task['method'] in {'pdf_secure', 'ocr_table', 'ocr_image', 'ocr_pdf', 'format_center_convert', 'workflow_run', 'webauto_collect'}:
                task['args'], retryable = _safe_arguments(task['method'], task['args'])
                if not retryable:
                    task['retryable'] = False
                task['result'] = _history_result(task['method'], task['args'], task.get('result'))
            if task.get('status') in {'queued', 'running', 'canceling'}:
                task['status'] = 'interrupted'
                task['message'] = '应用在任务完成前退出，请核对已完成项后再继续'
                task['endedAt'] = time.time()
                interrupted.append(task)
            task_id = task['id']
            self._task_items[task_id] = task
            self._task_order.append(task_id)
        link_retries(self._task_items, self._task_order)
        if interrupted:
            self._task_store.update_records('tasks', 'tasks', interrupted)

    def _task_persist_locked(self, task) -> None:
        self._task_store.save_record('tasks', 'tasks', task, self._task_store_path, prepend=True)

    def _task_write_completion(self, task):
        # A database error after files were delivered must neither kill the
        # only worker nor change a completed operation into an automatic retry.
        task.pop('persistenceWarning', None)
        try:
            self._task_persist_locked(task)
        except Exception:
            task['persistenceWarning'] = '本次状态未能保存到本机数据库，请先检查磁盘空间和权限'

    def _task_snapshot(self, task: Dict[str, Any]) -> Dict[str, Any]:
        snapshot = dict(task)
        if task.get('method') in {'pdf_secure', 'ocr_table', 'ocr_image', 'ocr_pdf'}:
            snapshot['args'], safe = _safe_arguments(task['method'], task.get('args') or [])
            snapshot['result'] = _history_result(task['method'], snapshot['args'], task.get('result'))
            if not safe:
                snapshot['retryable'] = False
        snapshot['inputOrigins'] = [
            {**item, 'sourceAvailable': item.get('sourceTaskId') in self._task_items}
            for item in task.get('inputOrigins', []) if isinstance(item, dict)
        ]
        if task.get('retriedBy'):
            snapshot['latestRetryId'] = successor(self._task_items, task)
        snapshot['outputs'] = _task_assets(task)
        if snapshot.get('inputItems'):
            completed = {}
            for item in task_item_results(task):
                completed.setdefault(item['input'], deque()).append(item)
            fallback = snapshot['status'] if snapshot['status'] in {'canceled', 'interrupted', 'failed'} else 'pending'
            snapshot['itemResults'] = [
                completed[path].popleft() if completed.get(path) else {'input': path, 'status': fallback, 'outputs': []}
                for path in snapshot['inputItems']
            ]
        elif task.get('itemResults'):
            snapshot['itemResults'] = task_item_results(task)
        if task.get('method') == 'file_batch_delete':
            snapshot['itemResults'] = [
                {**row, 'outputAssets': [], 'outputs': []} for row in snapshot.get('itemResults') or []
            ]
        diagnosis = _task_diagnosis(snapshot)
        if diagnosis:
            snapshot['diagnosis'] = diagnosis
            if diagnosis['category'] == 'manual':
                snapshot['retryable'] = False
        else:
            snapshot.pop('diagnosis', None)
        return snapshot

    @staticmethod
    def _task_stats(tasks: List[Dict[str, Any]]) -> Dict[str, Any]:
        status_counts = {status: 0 for status in _TASK_STATUSES}
        method_metrics: Dict[str, Dict[str, Any]] = {}
        durations = []
        first_day = date.today() - timedelta(days=6)
        daily = {
            first_day + timedelta(days=offset): {'total': 0, 'success': 0, 'attention': 0}
            for offset in range(7)
        }
        for task in tasks:
            status = str(task.get('status') or '')
            if status in status_counts:
                status_counts[status] += 1
            method = str(task.get('method') or '')
            metric = method_metrics.setdefault(
                method,
                {'method': method, 'total': 0, 'success': 0, 'attention': 0, 'decisive': 0, 'durationTotal': 0.0, 'durationCount': 0},
            )
            metric['total'] += 1
            if status in {'success', 'partial', 'failed'}:
                metric['decisive'] += 1
            if status == 'success':
                metric['success'] += 1
            if status in {'partial', 'failed', 'interrupted', 'canceled'}:
                metric['attention'] += 1
            started_at = task.get('startedAt')
            ended_at = task.get('endedAt')
            if isinstance(started_at, (int, float)) and isinstance(ended_at, (int, float)):
                duration = max(0.0, ended_at - started_at)
                durations.append(duration)
                metric['durationTotal'] += duration
                metric['durationCount'] += 1
            created_at = task.get('createdAt')
            if isinstance(created_at, (int, float)):
                try:
                    task_day = date.fromtimestamp(created_at)
                except (ValueError, OverflowError, OSError):
                    continue
                if task_day in daily:
                    daily[task_day]['total'] += 1
                    if status == 'success':
                        daily[task_day]['success'] += 1
                    if status in {'partial', 'failed', 'interrupted', 'canceled'}:
                        daily[task_day]['attention'] += 1

        method_stats = []
        for metric in method_metrics.values():
            decisive = metric['decisive']
            method_stats.append({
                'method': metric['method'],
                'total': metric['total'],
                'success': metric['success'],
                'attention': metric['attention'],
                'successRate': round(metric['success'] * 100 / decisive, 1) if decisive else 0,
                'averageDurationSeconds': round(metric['durationTotal'] / metric['durationCount'], 2) if metric['durationCount'] else 0,
            })
        method_stats.sort(key=lambda item: (-item['attention'], -item['total'], -item['averageDurationSeconds'], item['method']))
        decisive = status_counts['success'] + status_counts['partial'] + status_counts['failed']
        return {
            'total': len(tasks),
            'active': status_counts['queued'] + status_counts['running'] + status_counts['canceling'],
            'attention': status_counts['partial'] + status_counts['failed'] + status_counts['interrupted'] + status_counts['canceled'],
            'finished': len(tasks) - status_counts['queued'] - status_counts['running'] - status_counts['canceling'],
            'successRate': round(status_counts['success'] * 100 / decisive, 1) if decisive else 0,
            'averageDurationSeconds': round(sum(durations) / len(durations), 2) if durations else 0,
            'statusCounts': status_counts,
            'methodCounts': {item['method']: item['total'] for item in method_stats},
            'daily': [
                {'date': day.isoformat(), **values}
                for day, values in daily.items()
            ],
            'methodStats': method_stats,
        }

    @staticmethod
    def _task_ok(result: Any) -> bool:
        return isinstance(result, dict) and (result.get('code') == 0 or result.get('success') is True)

    @staticmethod
    def _task_message(result: Any, ok: bool) -> str:
        if isinstance(result, dict):
            message = result.get('msg') if result.get('msg') is not None else result.get('message')
            if message:
                return str(message)
        return '处理完成' if ok else '处理失败'

    def _task_worker(self) -> None:
        while True:
            with self._task_condition:
                while not self._task_stopping and (self._task_paused or not self._task_queue):
                    self._task_condition.wait(timeout=0.5)
                if self._task_stopping:
                    return
                task_id = self._task_queue.popleft()
                self._task_queue_version += 1
                task = self._task_items.get(task_id)
                if not task or task.get('status') != 'queued':
                    continue
                task['status'] = 'running'
                task['startedAt'] = time.time()
                task['progress'] = None
                task['message'] = '正在处理'
                cancellation = self._task_cancel_events.setdefault(task_id, threading.Event())
                try:
                    self._task_persist_locked(task)
                except Exception as exc:
                    task.update(status='failed', progress=100, endedAt=time.time(),
                                message=f'无法保存任务状态，未执行文件处理：{exc}')
                    task['result'] = {'code': -1, 'msg': task['message']}
                    self._task_runtime_args.pop(task_id, None)
                    self._task_cancel_events.pop(task_id, None)
                    self._task_condition.notify_all()
                    continue
                self._task_last_progress_save = time.monotonic()
                method = task['method']
                args, versions = self._task_runtime_args.pop(task_id, (task.get('args', []), {}))
            context = TaskContext(cancel=cancellation, callback=lambda payload: self._task_report(task_id, payload))
            try:
                handler = getattr(self, method, None)
                if not callable(handler) or method not in TRACKED_METHODS:
                    raise ValueError(f'不支持的任务方法：{method}')
                with task_context(context):
                    if versions:
                        origins = task.get('inputOrigins', [])
                        kept = current_origins(origins, versions)
                        if len(kept) < len(origins):
                            with self._task_condition:
                                task['inputOrigins'] = kept
                                count = len(origins) - len(kept)
                                task['inputOriginWarnings'].append(
                                    f'{count} 项输入与来源文件版本不符或已无法核对，已解除对应来源关联')
                                self._task_write_completion(task)
                    if getattr(self, '_host', None) and method.startswith(ISOLATED_PREFIXES):
                        result = run_in_worker(method, args, context)
                    elif getattr(self, '_host', None):
                        result = execute_operation(method, handler, args)
                    else:
                        result = handler(*args)
                if not isinstance(result, dict):
                    raise ValueError('处理组件未返回有效的任务结果')
                if context.outputs:
                    result['outputAssets'] = recorded_files(context.outputs, result.get('outputAssets') or [],
                                                            include_internal=True)
                ok = self._task_ok(result)
                safe_result, _ = _json_safe(_history_result(method, args, result))
                with self._task_condition:
                    task = self._task_items.get(task_id)
                    if not task:
                        continue
                    task['result'] = safe_result
                    task['progress'] = 100
                    task['endedAt'] = time.time()
                    stop_requested = task.get('cancelRequested') or cancellation.is_set()
                    # A stop request may race with cleanup after the operation
                    # returned. The complete result takes precedence over it.
                    if ok and not (result.get('partial') or result.get('stopped') or result.get('canceled')):
                        task['status'] = 'success'
                        task['message'] = self._task_message(result, True)
                        if stop_requested:
                            task['cancelRequested'] = False
                            task['message'] = '停止前已完成。' + task['message']
                    elif stop_requested:
                        task['status'] = 'interrupted' if self._task_stopping else 'canceled'
                        task['message'] = '处理已停止，已完成输出将保留'
                    else:
                        task['status'] = 'partial' if result.get('partial') or result.get('outputAssets') else 'failed'
                        task['message'] = self._task_message(result, ok)
                    self._task_cancel_events.pop(task_id, None)
                    self._task_write_completion(task)
                    self._task_condition.notify_all()
            except Exception as exc:
                with self._task_condition:
                    task = self._task_items.get(task_id)
                    if task:
                        error_code = getattr(exc, 'error_code', None)
                        if not error_code:
                            error_code = 'CANCELED' if isinstance(exc, TaskCancelled) else 'OPERATION_FAILED'
                        if error_code == 'INTERRUPTED' or (cancellation.is_set() and self._task_stopping):
                            task['status'] = 'interrupted'
                        elif cancellation.is_set() or error_code == 'CANCELED':
                            task['status'] = 'canceled'
                        else:
                            task['status'] = 'partial' if context.outputs else 'failed'
                        task['progress'] = 100
                        task['endedAt'] = time.time()
                        task['message'] = str(exc)
                        task['result'] = {'code': -1, 'msg': str(exc), 'errorCode': error_code,
                                          'outputAssets': context.outputs, 'itemResults': task.get('itemResults', [])}
                        self._task_cancel_events.pop(task_id, None)
                        self._task_write_completion(task)
                        self._task_condition.notify_all()
            finally:
                # Release raw inputs, large previews and the last job's context
                # while idle. History retains only the persisted representation.
                args = versions = origins = kept = result = safe_result = context = None

    def _task_report(self, task_id, payload):
        with self._task_condition:
            task = self._task_items.get(task_id)
            if not task:
                return
            asset = payload.get('outputAsset')
            if asset:
                # TaskContext.add_output already deduplicates the stream.
                task.setdefault('outputs', []).append(asset)
            if payload.get('itemResult'):
                task.setdefault('itemResults', []).append(payload['itemResult'])
            if isinstance(payload.get('inputItems'), list):
                task['inputItems'] = payload['inputItems']
                if payload.get('inputMoment'):
                    task['inputMoment'] = payload['inputMoment']
                else:
                    task.pop('inputMoment', None)
            if isinstance(payload.get('itemResults'), list):
                task['itemResults'] = payload['itemResults']
            for key in ('current', 'total', 'progress', 'message', 'workflowRunId', 'workflowStepId'):
                if key in payload and (task.get('status') != 'canceling' or key.startswith('workflow')):
                    task[key] = payload[key]
            now = time.monotonic()
            # A batch can publish thousands of items. Keep live state in memory,
            # checkpoint the input manifest, and coalesce intermediate writes.
            if payload.get('inputItems') or payload.get('workflowRunId'):
                self._task_persist_locked(task)
                self._task_last_progress_save = now
            elif now - getattr(self, '_task_last_progress_save', 0) >= 0.5:
                self._task_write_completion(task)
                self._task_last_progress_save = now

    def _workflow_task_index(self):
        """Associate runs with their newest retained task, even outside the GUI page."""
        self._tasks_ensure()
        with self._task_condition:
            index = {}
            for identity in self._task_order:
                task = self._task_items.get(identity)
                if not task or task.get('method') != 'workflow_run':
                    continue
                result = task.get('result')
                run = result.get('run') if isinstance(result, dict) else None
                run_id = task.get('workflowRunId') or (run.get('id') if isinstance(run, dict) else None)
                if run_id:
                    index.setdefault(str(run_id), identity)
            return index

    def task_methods(self):
        return api_success(methods=sorted(TRACKED_METHODS))

    def task_submit(self, options: Dict | None = None):
        return self._task_create(options)

    def _task_create(self, options=None, *, retry_source=None):
        try:
            self._tasks_ensure()
            options = options or {}
            method = str(options.get('method') or '')
            args = options.get('args') or []
            if method not in TRACKED_METHODS:
                return api_error(f'方法不能进入任务队列：{method}')
            if not isinstance(args, list):
                return api_error('任务参数必须是数组')
            try:
                priority = int(options.get('priority') or 0)
            except (ValueError, TypeError, OverflowError):
                return api_error('任务优先级必须是整数')
            if method == 'workflow_run':
                if len(args) != 1 or not isinstance(args[0], dict):
                    return api_error('请先选择一个已保存的工作流')
                # Resolve before taking the task lock. A retry may have retained
                # a version pin from a submission that never began its first step.
                args = [self._workflow_queue_args(args[0])]
            safe_args, retryable = _safe_arguments(method, args)
            task_id = uuid.uuid4().hex
            created_at = time.time()
            task = {
                'id': task_id,
                'schemaVersion': 3,
                'method': method,
                'args': safe_args,
                'retryable': retryable,
                'retryOf': retry_source['id'] if retry_source is not None else '',
                'status': 'queued',
                'progress': 0,
                'message': '等待执行',
                'createdAt': created_at,
                'startedAt': None,
                'endedAt': None,
                'cancelRequested': False,
                'result': None,
            }
            if args and isinstance(args[0], dict):
                location = relative_workdir(method, args[0])
                if location:
                    task['workingDirectoryId'] = location
            with self._task_condition:
                if self._task_stopping:
                    return api_error('应用正在关闭，无法加入新任务')
                if retry_source is not None:
                    if self._task_items.get(retry_source['id']) is not retry_source:
                        return api_error('原任务已清理，未创建重试任务')
                    if retry_source.get('retriedBy'):
                        return api_error('原任务已重试，请查看后续记录',
                                         latestRetryId=successor(self._task_items, retry_source))
                sources = {}

                def source_lookup(identity):
                    if identity not in sources:
                        source = self._task_items.get(identity)
                        sources[identity] = {
                            'method': source['method'], 'createdAt': source.get('createdAt'),
                            'outputs': _task_assets(source),
                        } if source else None
                    return sources[identity]

                raw_origins = options.get('inputOrigins')
                if retry_source is not None:
                    raw_origins = retry_origins(retry_source.get('inputOrigins', []), method, args)
                task['inputOrigins'], task['inputOriginWarnings'] = validate_origins(
                    raw_origins, method, args, source_lookup)
                versions = origin_versions(task['inputOrigins'], source_lookup)
                # Publish to the worker only after persistence succeeds.
                self._task_persist_locked(task)
                self._task_items[task_id] = task
                if retry_source is not None:
                    retry_source['retriedBy'] = task_id
                self._task_order.insert(0, task_id)
                self._task_runtime_args[task_id] = (args, versions)
                if priority > 0:
                    self._task_queue.appendleft(task_id)
                else:
                    self._task_queue.append(task_id)
                self._task_queue_version += 1
                snapshot = self._task_snapshot(task)
                self._task_condition.notify_all()
            return api_success('任务已加入队列', taskId=task_id, task=snapshot)
        except Exception as exc:
            return api_error(f'创建任务失败：{exc}')

    def task_sync(self, options=None):
        """One lightweight bridge call for all observed and active tasks."""
        self._tasks_ensure()
        ids = {item for item in (options or {}).get('ids') or [] if isinstance(item, str)}
        compact = (options or {}).get('compact') is True
        progress_fields = ('id', 'method', 'status', 'progress', 'message', 'createdAt', 'startedAt',
                           'endedAt', 'current', 'total', 'workflowRunId', 'retryable')
        with self._task_lock:
            selected = []
            for item in self._task_items.values():
                running = item.get('status') in {'queued', 'running', 'canceling'}
                if item['id'] not in ids and not running:
                    continue
                if compact and running:
                    selected.append({**{key: item[key] for key in progress_fields if key in item}, 'statusOnly': True})
                else:
                    selected.append(self._task_snapshot(item))
            return api_success(tasks=selected, paused=self._task_paused, missingIds=sorted(ids - self._task_items.keys()))

    def task_import_legacy(self, options=None):
        """Import former browser history without enqueueing or repeating operations."""
        try:
            self._tasks_ensure()
            records = (options or {}).get('tasks') or []
            if not isinstance(records, list) or len(records) > 1000:
                raise ValueError('旧任务记录格式错误或超过单批迁移上限')
            incoming = {}
            with self._task_condition:
                for record in records:
                    imported_record = legacy_task_record(record)
                    if not imported_record or imported_record['id'] in self._task_items:
                        continue
                    incoming.setdefault(imported_record['id'], imported_record)
                if incoming:
                    ordered = sorted([*self._task_items.values(), *incoming.values()],
                                     key=lambda row: row.get('createdAt') or 0, reverse=True)
                    self._task_store.save('tasks', {'schemaVersion': 3, 'paused': self._task_paused, 'tasks': ordered})
                    self._task_items.update(incoming)
                    self._task_order = [row['id'] for row in ordered]
            return api_success('旧任务记录迁移完成', imported=len(incoming))
        except Exception as exc:
            return api_error(f'旧记录迁移失败：{exc}')

    def task_get(self, options: Dict | str | None = None):
        try:
            self._tasks_ensure()
            task_id = str(options.get('id') if isinstance(options, dict) else options or '')
            with self._task_lock:
                task = self._task_items.get(task_id)
                if not task:
                    return api_error('任务不存在')
                return api_success(task=self._task_snapshot(task), paused=self._task_paused)
        except Exception as exc:
            return api_error(f'读取任务失败：{exc}')

    def task_export(self, options=None):
        """Export an explicit, ordered set of records, independent of the UI cache."""
        try:
            self._tasks_ensure()
            options = options or {}
            identities = options.get('ids')
            if not isinstance(identities, list) or not identities or not all(isinstance(i, str) and i for i in identities):
                return api_error('没有可导出的任务')
            identities = list(dict.fromkeys(identities))
            with self._task_lock:
                if not all(identity in self._task_items for identity in identities):
                    return api_error('部分任务已清理，请刷新列表后重新导出')
                tasks = [self._task_snapshot(self._task_items[identity]) for identity in identities]
                for task in tasks:
                    for key in ('itemResults', 'inputItems'):
                        if isinstance(task.get(key), list):
                            task[key] = list(task[key])
                stats = self._task_stats(tasks)
            filters = {key: value for key, value in (options.get('filters') or {}).items()
                       if key in {'query', 'status', 'tool', 'scope', 'taskId'} and isinstance(value, str)}
            exported = export_history(options.get('outputDir', ''), options.get('format'), tasks, filters, stats)
            return api_success('任务记录已导出', **exported)
        except Exception as exc:
            return api_error(f'导出任务记录失败：{exc}')

    def task_chain_plan(self, options=None):
        """Reconstruct a template exclusively from recorded, verified task links."""
        try:
            from api.workflow import WORKFLOW_METHODS
            self._tasks_ensure()
            identity = (options or {}).get('id')
            with self._task_lock:
                def lookup(task_id):
                    task = self._task_items.get(task_id)
                    return self._task_snapshot(task) if task else None

                plan = ChainPlanner(lookup, WORKFLOW_METHODS).plan(identity)
            return api_success('工作流草稿已生成', **plan)
        except Exception as exc:
            return api_error(f'无法生成工作流：{exc}')

    def task_check_outputs(self, options=None):
        """Inspect only recorded output paths. Slow volumes must not stop the queue."""
        try:
            self._tasks_ensure()
            options = options or {}
            paths = options.get('paths')
            if (not isinstance(paths, list) or not paths or len(paths) > 10000
                    or not all(isinstance(path, str) for path in paths)):
                return api_error('请选择 1 到 10000 个任务结果')
            with self._task_lock:
                task = self._task_items.get(str(options.get('id') or ''))
                if not task:
                    return api_success(sourceAvailable=False, files=[])
                recorded = {asset['path']: (asset.get('size'), asset.get('modified')) for asset in _task_assets(task)
                            if asset.get('kind') != 'directory'}
            files = [inspect_output(path, recorded.get(path)) for path in dict.fromkeys(paths)]
            return api_success(sourceAvailable=True, files=files)
        except Exception as exc:
            return api_error(f'核对任务结果失败：{exc}')

    def task_edit_inputs(self, options=None):
        """Check only inputs declared by the original operation, never its outputs."""
        try:
            self._tasks_ensure()
            options = options or {}
            with self._task_lock:
                task = self._task_items.get(str(options.get('id') or ''))
                if not task or task.get('status') not in {'failed', 'partial'}:
                    return api_error('任务已清理或不可修正，请刷新任务列表')
                if task.get('retriedBy'):
                    return api_error('此任务已有重试记录，请从最新一次处理结果中选择失败文件')
                allowed = failed_input_paths(task)
            paths = options.get('paths')
            if not isinstance(paths, list) or not paths or len(paths) > 10000:
                return api_error('请选择 1 到 10000 个失败文件')
            existing, missing, seen = [], [], set()
            for raw in paths:
                identity = path_identity(raw)
                if not identity or identity not in allowed or not os.path.isabs(raw):
                    return api_error('包含无法对应到原任务主输入的文件，请回原工具重新选择')
                if identity in seen:
                    continue
                seen.add(identity)
                try:
                    valid = Path(raw).is_file()
                except OSError:
                    valid = False
                (existing if valid else missing).append(raw)
            with self._task_lock:
                if self._task_items.get(task['id']) is not task or task.get('retriedBy'):
                    return api_error('核对文件期间任务已清理或重试，请刷新任务列表')
            return api_success(existing=existing, missing=missing)
        except Exception as exc:
            return api_error(f'检查失败文件时出错：{exc}')

    def task_list(self, options: Dict | None = None):
        try:
            self._tasks_ensure()
            options = options or {}
            page_size = max(1, min(_MAX_TASKS, int(options.get('pageSize') or options.get('limit') or 100)))
            page = max(1, int(options.get('page') or 1))
            raw_statuses = options.get('statuses') if options.get('statuses') is not None else options.get('status')
            if isinstance(raw_statuses, str):
                raw_statuses = [item.strip() for item in raw_statuses.split(',') if item.strip()]
            statuses = {str(item) for item in (raw_statuses or []) if str(item) in _TASK_STATUSES}
            method = str(options.get('method') or '').strip()
            query = str(options.get('query') or options.get('search') or '').strip().lower()
            tool = str(options.get('tool') or '')
            selected_id = str(options.get('taskId') or '')
            include_index = options.get('includeIndex') is True
            with self._task_lock:
                positions = {identity: position for position, identity in enumerate(self._task_queue, 1)}
                all_tasks = [self._task_items[identity] for identity in self._task_order if identity in self._task_items]
                tasks = []
                for task in all_tasks:
                    descriptor = OPERATIONS.get(task.get('method'))
                    if selected_id and task.get('id') != selected_id:
                        continue
                    if tool and (not descriptor or descriptor.tool != tool):
                        continue
                    if statuses and task.get('status') not in statuses:
                        continue
                    if method and task.get('method') != method:
                        continue
                    if query:
                        output_paths = ' '.join(item['path'] for item in _task_assets(task))
                        diagnosis = _task_diagnosis(task) or {}
                        haystack = ' '.join([
                            *(str(task.get(key) or '') for key in ('id', 'method', 'message', 'retryOf')),
                            descriptor.label if descriptor else '',
                            *primary_paths(task.get('method'), task.get('args')),
                            *(str(path) for path in task.get('inputItems') or []),
                            output_paths,
                            str(diagnosis.get('title') or ''),
                            str(diagnosis.get('suggestion') or ''),
                        ]).lower()
                        if query not in haystack:
                            continue
                    tasks.append(task)

                if options.get('order') == 'execution':
                    def position(task):
                        if task['status'] in {'running', 'canceling'}:
                            return 0
                        return positions.get(task['id'], len(positions) + 1)
                    tasks.sort(key=position)
                total = len(tasks)
                offset = (page - 1) * page_size
                page_tasks = [self._task_snapshot(task) for task in tasks[offset:offset + page_size]]
                for task in page_tasks:
                    if task['id'] in positions:
                        task['queuePosition'] = positions[task['id']]
                        inputs = primary_paths(task.get('method'), task.get('args'))
                        if inputs:
                            task['queueExample'] = min(inputs)
                            task['queueFileCount'] = len(inputs)
                # Keep the page light while exposing the complete selection scope.
                # Arguments and result content are fetched only for the chosen IDs.
                index = {}
                if include_index:
                    index['matchingIds'] = [task['id'] for task in tasks]
                    index['taskIndex'] = [
                        {**{key: task.get(key) for key in ('id', 'method', 'status', 'createdAt', 'endedAt')},
                         'retryable': bool(task.get('retryable') and not task.get('retriedBy') and not retry_issue(task))}
                        for task in all_tasks
                    ]
                    index['outputCount'] = sum(
                        1 for task in all_tasks for asset in _task_assets(task)
                        if asset.get('kind') != 'directory'
                    )
                return api_success(
                    tasks=page_tasks,
                    **index,
                    paused=self._task_paused,
                    queueSize=len(positions),
                    queueVersion=self._task_queue_version,
                    stats=self._task_stats(all_tasks),
                    total=total,
                    page=page,
                    pageSize=page_size,
                    hasMore=offset + len(page_tasks) < total,
                )
        except Exception as exc:
            return api_error(f'读取任务列表失败：{exc}')

    def task_cancel(self, options: Dict | str | None = None):
        try:
            self._tasks_ensure()
            task_id = str(options.get('id') if isinstance(options, dict) else options or '')
            with self._task_condition:
                task = self._task_items.get(task_id)
                if not task:
                    return api_error('任务不存在')
                if task.get('status') == 'queued':
                    try:
                        self._task_queue.remove(task_id)
                        self._task_queue_version += 1
                    except ValueError:
                        pass
                    self._task_runtime_args.pop(task_id, None)
                    task['status'] = 'canceled'
                    task['message'] = '任务已取消'
                    task['endedAt'] = time.time()
                    task['progress'] = 100
                elif task.get('status') in {'running', 'canceling'}:
                    task['cancelRequested'] = True
                    task['status'] = 'canceling'
                    task['message'] = '正在停止处理，已完成输出将保留'
                    self._task_cancel_events.setdefault(task_id, threading.Event()).set()
                else:
                    return api_error('该任务已经结束')
                self._task_write_completion(task)
                self._task_condition.notify_all()
                return api_success(task=self._task_snapshot(task))
        except Exception as exc:
            return api_error(f'取消任务失败：{exc}')

    def task_retry(self, options: Dict | str | None = None):
        task_id = str(options.get('id') if isinstance(options, dict) else options or '')
        return self._retry_task(task_id, priority=True)

    def _retry_task(self, task_id, *, priority):
        self._tasks_ensure()
        with self._task_lock:
            task = self._task_items.get(task_id)
            if not task:
                return api_error('任务不存在')
            if task.get('status') not in {'partial', 'failed', 'interrupted', 'canceled'}:
                return api_error('只有失败、中断或取消的任务可以重试')
            if task.get('retriedBy'):
                latest = successor(self._task_items, task)
                message = '这次任务已重试，请查看最新重试记录' if latest else '重试记录已清理，请在原工具核对剩余文件'
                return api_error(message, latestRetryId=latest)
            method = task['method']
            blocked = retry_issue(task)
            if blocked:
                return api_error(blocked)
            args, safe = _safe_arguments(method, task.get('args') or [])
            if not task.get('retryable', False) or not safe:
                return api_error('任务包含敏感或过大的参数，请返回工具页面重新提交')
        # Retry planning may need network drives. The original is terminal and
        # _task_create rechecks both its identity and successor under the lock.
        if args and isinstance(args[0], dict):
            try:
                prepare_retry(task, args[0])
            except (OSError, RuntimeError, TypeError, KeyError, ValueError, AttributeError) as exc:
                return api_error(f'无法核对原有的逐项记录，请在工具中重新选择输入：{exc}')
        return self._task_create({'method': method, 'args': args, 'priority': int(priority)}, retry_source=task)

    @staticmethod
    def _task_batch_ids(options: Dict | None = None) -> List[str]:
        if not isinstance(options, dict):
            return []
        raw_ids = options.get('ids') or []
        if isinstance(raw_ids, str):
            raw_ids = [raw_ids]
        if not isinstance(raw_ids, list):
            return []
        output = []
        seen = set()
        for raw_id in raw_ids:
            task_id = str(raw_id or '').strip()
            if task_id and task_id not in seen:
                output.append(task_id)
                seen.add(task_id)
        return output

    def task_queue_move(self, options=None):
        """Move pending tasks together in execution order. Never displace a running task."""
        self._tasks_ensure()
        ids = set(self._task_batch_ids(options))
        if not ids:
            return api_error('请选择排队中的任务')
        move = options.get('move')
        if move not in ('first', 'last', 'up', 'down') or (len(ids) > 1 and move in ('up', 'down')):
            return api_error('请选择移到队首、移到队尾，或单独上移、下移一项')
        with self._task_condition:
            if self._task_stopping:
                return api_error('应用正在关闭，无法调整顺序')
            if options.get('queueVersion') != self._task_queue_version:
                return api_error('排队任务已变化，请确认最新顺序后再调整')
            before = list(self._task_queue)
            moving = [identity for identity in before if identity in ids]
            if len(moving) != len(ids):
                return api_error('部分任务已开始或取消，无法调整顺序')
            retained = [identity for identity in before if identity not in ids]
            if move == 'first':
                destination = 0
            elif move == 'last':
                destination = len(retained)
            else:
                offset = -1 if move == 'up' else 1
                destination = max(0, min(before.index(moving[0]) + offset, len(retained)))
            after = retained[:destination] + moving + retained[destination:]
            if after != before:
                # The desktop deliberately marks unfinished work interrupted on
                # restart. Only the current in-memory queue has an execution order.
                self._task_queue = deque(after)
                self._task_queue_version += 1
                self._task_condition.notify_all()
            return api_success('排队顺序已更新', position=destination + 1, count=len(moving),
                               queueVersion=self._task_queue_version)

    def _task_batch_action(self, options: Dict | None, action: str):
        task_ids = self._task_batch_ids(options)
        if not task_ids:
            return api_error('请选择至少一个任务')
        results = []
        for task_id in task_ids:
            # Appending maintains the selected order across successive UI batches,
            # even as the worker starts picking up the first submissions.
            outcome = self.task_cancel(task_id) if action == 'cancel' else self._retry_task(task_id, priority=False)
            ok = self._task_ok(outcome)
            result = {
                'id': task_id,
                'ok': ok,
                'message': self._task_message(outcome, ok),
            }
            if isinstance(outcome, dict) and outcome.get('taskId'):
                result['taskId'] = outcome['taskId']
            results.append(result)
        succeeded = sum(1 for item in results if item['ok'])
        failed = len(results) - succeeded
        label = '取消' if action == 'cancel' else '重试'
        payload = {'results': results, 'succeeded': succeeded, 'failed': failed}
        if not succeeded:
            return api_error(f'批量{label}失败', **payload)
        return api_success(f'已{label} {succeeded} 个任务，失败 {failed} 个', **payload)

    def task_batch_cancel(self, options: Dict | None = None):
        return self._task_batch_action(options, 'cancel')

    def task_batch_retry(self, options: Dict | None = None):
        return self._task_batch_action(options, 'retry')

    def _set_queue_pause(self, paused):
        try:
            self._tasks_ensure()
            with self._task_condition:
                self._task_store.update_records('tasks', 'tasks', metadata={'paused': paused})
                self._task_paused = paused
                if not paused:
                    self._task_condition.notify_all()
            return api_success('任务队列已暂停，正在运行的任务会继续处理' if paused else '任务队列已继续', paused=paused)
        except Exception as exc:
            return api_error(f'无法保存队列状态：{exc}')

    def task_queue_pause(self):
        return self._set_queue_pause(True)

    def task_queue_resume(self):
        return self._set_queue_pause(False)

    def task_clear(self, options: Dict | None = None):
        """Preview or remove a bounded subset of terminal task history."""
        try:
            self._tasks_ensure()
            options = options or {}
            raw_statuses = options.get('statuses') if options.get('statuses') is not None else options.get('status')
            statuses_supplied = raw_statuses is not None
            if isinstance(raw_statuses, str):
                raw_statuses = [item.strip() for item in raw_statuses.split(',') if item.strip()]
            statuses = {str(item) for item in (raw_statuses if statuses_supplied else _TERMINAL_STATUSES)} & _TERMINAL_STATUSES
            if not statuses:
                return api_error('请选择至少一种可清理的结束状态')
            ids_supplied = options.get('ids') is not None
            raw_ids = options.get('ids')
            if ids_supplied and not isinstance(raw_ids, (list, str)):
                return api_error('任务清理范围无效')
            ids = ({raw_ids} if isinstance(raw_ids, str)
                   else {identity for identity in (raw_ids or []) if isinstance(identity, str)})
            method = str(options.get('method') or '').strip()
            before = recorded_time(options.get('before') or 0)
            if before is None or before < 0:
                return api_error('清理时间无效')
            dry_run = bool(options.get('dryRun'))
            with self._task_condition:
                removable = []
                for task_id in self._task_order:
                    task = self._task_items.get(task_id, {})
                    if task.get('status') not in statuses:
                        continue
                    if ids_supplied and task_id not in ids:
                        continue
                    if method and task.get('method') != method:
                        continue
                    ended_at = task.get('endedAt') or task.get('createdAt')
                    if before and (not isinstance(ended_at, (int, float)) or ended_at >= before):
                        continue
                    removable.append(task_id)
                if dry_run:
                    return api_success(
                        '清理预览已生成',
                        removableCount=len(removable),
                        removableIds=removable,
                        statuses=sorted(statuses),
                    )
                removable_set = set(removable)
                if removable_set:
                    links = list(retained_retry_links(self._task_items, removable_set))
                    self._task_store.update_records('tasks', 'tasks', links, remove_ids=removable)
                    for link in links:
                        self._task_items[link['id']]['retriedBy'] = link['retriedBy']
                    self._task_order = [identity for identity in self._task_order if identity not in removable_set]
                    for task_id in removable:
                        self._task_items.pop(task_id, None)
                        self._task_runtime_args.pop(task_id, None)
            return api_success(
                f'已清除 {len(removable)} 条任务记录',
                removedCount=len(removable),
                removedIds=removable,
            )
        except Exception as exc:
            return api_error(f'清理任务记录失败：{exc}')

    def task_shutdown(self):
        if not getattr(self, '_task_ready', False):
            return
        try:
            with self._task_condition:
                self._task_stopping = True
                for task_id, cancellation in self._task_cancel_events.items():
                    cancellation.set()
                    if task_id in self._task_items:
                        self._task_items[task_id]['cancelRequested'] = True
                pending = []
                for task_id in list(self._task_queue):
                    self._task_runtime_args.pop(task_id, None)
                    task = self._task_items.get(task_id)
                    if task and task.get('status') == 'queued':
                        task['status'] = 'interrupted'
                        task['message'] = '应用关闭，任务尚未开始'
                        task['endedAt'] = time.time()
                        pending.append(task)
                self._task_queue.clear()
                self._task_queue_version += 1
                pending.extend(task for task in self._task_items.values() if task.get('persistenceWarning'))
                self._task_condition.notify_all()
                if pending:
                    self._task_store.update_records('tasks', 'tasks', pending)
        finally:
            # Cancellation includes a cooperative grace period, native helper
            # shutdown, private staging cleanup and the final history write.
            # A failed history write must not skip the worker's cleanup window.
            self._task_worker_thread.join(timeout=15)
            if self._task_worker_thread.is_alive():
                raise RuntimeError('仍有处理进程未完成收尾，请在下次启动时核对任务记录及临时文件')
