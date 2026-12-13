"""Derive retry eligibility from confirmed inputs and completed work."""
from __future__ import annotations

import re
from collections import Counter

from api.core.conversion_inputs import pin_conversion_retry
from api.core.export_resume import EXPORT_METHODS
from api.core.input_origins import path_identity, primary_paths
from api.core.workflow_resume import ResumeBatch, directory_signature, replay_issue
from api.operations import OPERATIONS

_RETRY_STATES = {'failed', 'partial', 'canceled', 'interrupted'}


def task_item_results(task):
    result = task.get('result') if isinstance(task.get('result'), dict) else {}
    final = result.get('itemResults') if isinstance(result.get('itemResults'), list) else []
    streamed = task.get('itemResults') if isinstance(task.get('itemResults'), list) else []
    rows = final if len(final) >= len(streamed) else streamed
    return [item for item in rows if isinstance(item, dict) and isinstance(item.get('input'), str)]


def retry_context(task):
    result = task.get('result') if isinstance(task.get('result'), dict) else {}
    return {
        **result,
        **({'startedAt': task['startedAt']} if 'startedAt' in task else {}),
        'inputItems': task.get('inputItems') or result.get('inputItems') or [],
        'itemResults': task_item_results(task),
        'inputMoment': task.get('inputMoment') or result.get('inputMoment'),
        'outputAssets': result.get('outputAssets') or task.get('outputs') or [],
        'outputs': task.get('outputs') or result.get('outputs') or [],
    }


def retry_issue(task):
    """A disabled retry must have the same explanation in lists and single/batch actions."""
    status = task.get('status')
    if status not in _RETRY_STATES:
        return ''
    if task.get('retryable') is False:
        return '原参数含敏感内容、人工校对结果或超长数据，请在原工具重新填写'
    if task.get('workingDirectoryId') and task['workingDirectoryId'] != directory_signature():
        return '原任务使用相对路径且工作目录已改变，请重新选择输入和输出位置'
    method = task['method']
    values = task.get('args') or []
    params = values[0] if values and isinstance(values[0], dict) else {}
    result = task.get('result') if isinstance(task.get('result'), dict) else {}
    if (status in {'canceled', 'interrupted'} and (result.get('code') == 0 or result.get('success') is True)
            and not (result.get('partial') or result.get('stopped') or result.get('canceled'))):
        return '原操作在停止前已完成，请检查已有结果'
    if method == 'workflow_run':
        if result.get('errorCode') in {'WORKFLOW_CHANGED', 'WORKFLOW_HISTORY_INCOMPLETE'}:
            return result.get('msg') or '工作流版本或续跑记录有变，请在工作流中核对后重新运行'
        run = result.get('run') if isinstance(result.get('run'), dict) else {}
        if not (params.get('_queuedStepsSignature') or params.get('_resumeRunId') or run.get('id')
                or task.get('workflowRunId')):
            return '旧任务未记录工作流步骤版本，请在工作流中核对后重新运行'
    if method == 'document_index_build' or method in EXPORT_METHODS:
        return replay_issue(method, params, retry_context(task), status)
    if params.get('dryRun'):
        return ''
    if method == 'file_recycle_purge' and not re.fullmatch(r'[0-9a-f]{64}', str(params.get('fingerprint') or '')):
        return '旧记录缺少清理前的文件清单校验，请进入回收站重新预览'
    if method == 'file_recycle_restore':
        previous = retry_context(task)
        if (status in {'partial', 'interrupted'} or (status == 'canceled' and task.get('startedAt'))
                or previous['outputAssets'] or previous.get('restored')
                or any(item.get('status') == 'success' for item in previous['itemResults'])):
            return '回收批次中可能已有文件恢复，请重新预览剩余文件'
    if method.startswith('file_') or method == 'image_batch_rename':
        return replay_issue(method, params, retry_context(task), status)
    return ''


def _limit_legacy_retry(method, params, result):
    """Old batch records only listed failures. Never infer successes from output names."""
    descriptor = OPERATIONS.get(method)
    key = descriptor.batchKey if descriptor else None
    if method == 'format_center_convert':
        key = 'files' if params.get('files') else 'fileList'
    elif method == 'pdf_caj_to_pdf':
        key = 'files'
    if not key:
        return False
    failures = Counter(path_identity(row.get('input') or row.get('path')) if isinstance(row, dict) else None
                       for row in result['failures'])
    remaining = []
    matched = Counter()
    for source in params.get(key) or []:
        path = source.get('path') if isinstance(source, dict) else source
        identity = path_identity(path)
        if identity in failures:
            remaining.append(source)
            matched[identity] += 1
    if not remaining or None in failures or matched != failures:
        raise ValueError('无法将全部失败记录与原始文件一一对应')
    params[key] = remaining
    if method == 'format_center_convert':
        # Legacy partial results record only failed paths, sometimes out of order.
        failure_rows = [item if isinstance(item, dict) else {'input': item} for item in result['failures']]
        names = [item.get('path') if isinstance(item, dict) else item for item in remaining]
        params[key], _ = pin_conversion_retry(params, names, failure_rows)
    return True


def prepare_retry(task, params):
    method, previous = task['method'], retry_context(task)
    if method == 'webauto_collect' and previous.get('resultId'):
        params['retryResultId'] = previous['resultId']
    if method == 'workflow_run':
        run_id = (previous.get('run') or {}).get('id') or task.get('workflowRunId')
        if run_id:
            params['_resumeRunId'] = run_id
    if (method != 'document_index_build' and not previous['itemResults']
            and previous.get('failures') and task['status'] == 'partial'):
        if _limit_legacy_retry(method, params, previous):
            return
    batch = ResumeBatch.prepare(method, params, previous)
    if batch and batch.finished:
        raise ValueError('所有输入均已完成，无需重新执行')


def failed_input_paths(task):
    """Only failed primary files may be sent to an editor; skip ambiguous duplicates."""
    allowed = primary_paths(task.get('method'), task.get('args'))
    rows = task_item_results(task)
    result = task.get('result') if isinstance(task.get('result'), dict) else {}
    if not rows and result.get('failures'):
        rows = [{**item, 'status': 'failed'} for item in result['failures'] if isinstance(item, dict)]
    if not rows and task.get('status') == 'failed' and len(allowed) == 1:
        return allowed
    completed, failed = set(), set()
    for row in rows:
        path = path_identity(row.get('input') or row.get('path'))
        if row.get('status') == 'failed':
            failed.add(path)
        elif row.get('status') in {'success', 'skipped'}:
            completed.add(path)
    if task.get('status') == 'failed':
        failed.update(path_identity(path) for path in task.get('inputItems') or [])
    return allowed & (failed - completed)
