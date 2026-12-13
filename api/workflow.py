#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Safe, persistent workflows, interval schedules and folder watches."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Iterable, List

from api.core.context import TaskCancelled, TaskContext, checkpoint, current_context, report_progress, task_context
from api.core.export_resume import EXPORT_METHODS, dependency_review, has_mapped_outputs, merge_publications
from api.core.markdown_assets import published_images, watch_version
from api.core.store import StateStore
from api.core.worker import ISOLATED_PREFIXES, run_in_worker
from api.core.workflow_bindings import BINDING, validate_step_dependencies, walk_bindings
from api.core.workflow_bindings import resolve as _resolve
from api.core.workflow_resume import (
    CHECK_BEFORE_REPLAY,
    DependentBatch,
    ResumeBatch,
    directory_signature,
    files_producer,
    interrupted_result,
    outputs_missing,
    publish_step_rows,
    relative_workdir,
    replay_issue,
    saved_result,
)
from api.core.workflow_triggers import (
    matches_file,
    schedule_definition,
    trigger_inputs,
    trigger_preflight_inputs,
    watch_definition,
)
from api.operations import QUERY_METHODS, validate_operation_args
from api.utils.error_handler import api_error, api_success
from pyapp.config.config import Config

WORKFLOW_METHODS = {
    'format_center_convert', 'format_center_images_to_pdf', 'format_center_merge_pdfs',
    'image_format_convert', 'image_batch_compress', 'image_crop', 'image_add_watermark',
    'image_rotate_flip', 'image_concat', 'image_batch_rename', 'image_to_pdf', 'ocr_image',
    'pdf_convert_to_images', 'pdf_convert_to_scan', 'pdf_compress', 'pdf_merge', 'pdf_split',
    'pdf_cut', 'pdf_multi_cut', 'pdf_extract_text', 'ocr_pdf', 'pdf_to_word', 'pdf_extract_images',
    'pdf_page_workbench', 'pdf_secure', 'pdf_caj_to_pdf', 'word_split', 'word_cut', 'word_merge', 'word_batch_replace',
    'excel_process', 'excel_merge_tables', 'excel_column_profile', 'excel_split_by_column',
    'excel_quality_report', 'excel_compare',
    'text_format_json', 'text_case_transform', 'text_deduplicate_sort', 'text_batch_replace',
    'video_format_convert', 'video_compress', 'video_cut', 'video_extract_audio', 'video_concat',
    'file_search', 'file_auto_classify', 'file_batch_copy', 'file_batch_rename',
    'file_deduplicate', 'file_deduplicate_report', 'file_compress', 'file_decompress', 'seal_generate',
    'ocr_table', 'document_index_build',
}

_MAX_STEP_RETRIES = 5
_MAX_RETRY_DELAY_SECONDS = 300
_MAX_BUNDLE_BYTES = 2 * 1024 * 1024
_MAX_BUNDLE_WORKFLOWS = 100
_WORKFLOW_BUNDLE_TYPE = 'ppx-workflow-bundle'
_PRIVATE_FIELD = re.compile(r'(?:password|passwd|secret|token|cookie|authorization|apikey|redacttext)'
                            r'(?:s|value|confirm|confirmation|header|key|text)?\d*$')
_BAD_SCHEDULE = '定时配置无效，请检查运行间隔后重新保存'
_BAD_WATCH = '监听配置无效，请重新设置目录、扩展名和等待时间'
_WATCH_UNAVAILABLE = '监听目录暂时无法读取，恢复后会自动继续'
_SUBMISSION_UNKNOWN = '未能确认触发记录，请先在任务中心核对是否已提交'


def _schedule_times(schedule):
    try:
        due = float(schedule.get('nextRunAt') or 0)
        minutes = int(schedule.get('intervalMinutes') or 60)
        if not math.isfinite(due) or not 1 <= minutes <= 525_600:
            raise ValueError
        return due, minutes * 60
    except (TypeError, ValueError, OverflowError):
        raise ValueError(_BAD_SCHEDULE) from None


def _watch_delay(watch):
    path, extensions = watch.get('path'), watch.get('extensions') or []
    if not isinstance(path, str) or not path.strip() or '\x00' in path:
        raise ValueError(_BAD_WATCH)
    if not isinstance(extensions, list) or not all(isinstance(ext, str) for ext in extensions):
        raise ValueError(_BAD_WATCH)
    try:
        seconds = int(watch.get('debounceSeconds') or 3)
        if not 1 <= seconds <= 3600:
            raise ValueError
        return seconds
    except (TypeError, ValueError, OverflowError):
        raise ValueError(_BAD_WATCH) from None


BUILTIN_WORKFLOWS = [
    {
        'id': 'builtin-pdf-ocr-word',
        'name': '扫描 PDF → OCR → Word',
        'description': '把扫描件识别为可搜索 PDF，再转换为可编辑 Word。',
        'inputExample': {'filePath': '/path/to/scan.pdf', 'outputDir': '/path/to/output'},
        'steps': [
            {
                'id': 'ocr',
                'name': '扫描件 OCR',
                'method': 'ocr_pdf',
                'args': {
                    'filePath': '{{input.filePath}}',
                    'outputDir': '{{input.outputDir}}',
                    'outputMode': 'searchable_pdf',
                },
                'onError': 'stop',
            },
            {
                'id': 'word',
                'name': '转换为 Word',
                'method': 'pdf_to_word',
                'args': {
                    'filePath': '{{steps.ocr.pdfOutput}}',
                    'outputDir': '{{input.outputDir}}',
                    'textMode': 'auto',
                },
                'onError': 'stop',
            },
        ],
    },
    {
        'id': 'builtin-image-publish',
        'name': '图片水印 → 压缩',
        'description': '批量添加文字水印，再生成适合分享的压缩副本。',
        'inputExample': {
            'files': ['/path/to/image.png'],
            'outputDir': '/path/to/output',
            'watermarkText': '仅供内部使用',
        },
        'steps': [
            {
                'id': 'watermark',
                'name': '添加水印',
                'method': 'image_add_watermark',
                'args': {
                    'files': '{{input.files}}',
                    'outputDir': '{{input.outputDir}}',
                    'watermarkType': 'text',
                    'text': '{{input.watermarkText}}',
                    'position': 'bottom-right',
                    'opacity': 55,
                },
                'onError': 'stop',
            },
            {
                'id': 'compress',
                'name': '压缩分享副本',
                'method': 'image_batch_compress',
                'args': {
                    'files': '{{steps.watermark.files}}',
                    'outputDir': '{{input.outputDir}}',
                    'mode': 'quality',
                    'quality': 82,
                },
                'onError': 'stop',
            },
        ],
    },
    {
        'id': 'builtin-image-archive',
        'name': '图片压缩 → 归档',
        'description': '手动运行后保留源图片，生成压缩副本并打包为 ZIP；可在运行前修改输入和输出目录。',
        'inputExample': {'files': [], 'outputDir': '', 'archiveName': '图片分享包'},
        'steps': [
            {
                'id': 'compress', 'name': '压缩分享副本', 'method': 'image_batch_compress',
                'args': {'files': '{{input.files}}', 'outputDir': '{{input.outputDir}}', 'mode': 'quality', 'quality': 82},
                'onError': 'stop', 'onPartial': 'stop',
            },
            {
                'id': 'archive', 'name': '打包压缩副本', 'method': 'file_compress',
                'args': {'items': '{{steps.compress.outputPaths}}', 'outputDir': '{{input.outputDir}}',
                         'archiveName': '{{input.archiveName}}', 'format': 'zip'},
                'onError': 'stop', 'onPartial': 'stop',
            },
        ],
    },
    {
        'id': 'builtin-excel-quality',
        'name': 'Excel 清洗 → 质检报告',
        'description': '手动运行后保留源工作簿，生成去空格、可按列去重的清洗副本，并检查该副本。',
        'inputExample': {'filePath': '', 'outputDir': '', 'headerRow': 1, 'trimText': True, 'deduplicateColumns': []},
        'steps': [
            {
                'id': 'clean', 'name': '生成清洗副本', 'method': 'excel_process',
                'args': {'filePath': '{{input.filePath}}', 'outputDir': '{{input.outputDir}}',
                         'headerRow': '{{input.headerRow}}', 'trimText': '{{input.trimText}}',
                         'deduplicateColumns': '{{input.deduplicateColumns}}', 'exportCombined': True,
                         'exportGroups': False, 'exportJson': False},
                'onError': 'stop', 'onPartial': 'stop',
            },
            {
                'id': 'report', 'name': '检查清洗副本', 'method': 'excel_quality_report',
                'args': {'filePath': '{{steps.clean.combinedPath}}', 'outputDir': '{{input.outputDir}}',
                         'headerRow': 1, 'blankRatioThreshold': 0.5},
                'onError': 'stop', 'onPartial': 'stop',
            },
        ],
    },
    {
        'id': 'builtin-text-clean-format',
        'name': '文本去重 → 统一格式',
        'description': '逐行清除首尾空格和重复内容，再统一大小写或命名格式；结果可在运行记录中查看和复制。',
        'inputExample': {'content': '', 'mode': 'upper'},
        'steps': [
            {'id': 'clean', 'name': '逐行清理文本', 'method': 'text_deduplicate_sort',
             'args': {'content': '{{input.content}}', 'operation': 'deduplicate', 'trimWhitespace': True,
                      'keepEmpty': False, 'caseSensitive': True}, 'onError': 'stop', 'onPartial': 'stop'},
            {'id': 'format', 'name': '统一文本格式', 'method': 'text_case_transform',
             'args': {'content': '{{steps.clean.result}}', 'mode': '{{input.mode}}'},
             'onError': 'stop', 'onPartial': 'stop'},
        ],
    },
    {
        'id': 'builtin-search-archive',
        'name': '搜索文档 → 保留目录归档',
        'description': '按名称和扩展名搜索文档，再按来源相对路径打包；搜索不完整时停止，自动排除所选输出目录。',
        'inputExample': {'directory': '', 'outputDir': '', 'keyword': '',
                         'extensions': ['pdf', 'docx', 'xlsx', 'txt'], 'recursive': True,
                         'limit': 500, 'archiveName': '文档归档'},
        'steps': [
            {'id': 'search', 'name': '搜索要归档的文档', 'method': 'file_search',
             'args': {'directory': '{{input.directory}}', 'keyword': '{{input.keyword}}',
                      'extensions': '{{input.extensions}}', 'recursive': '{{input.recursive}}',
                      'limit': '{{input.limit}}', 'excludeDirectory': '{{input.outputDir}}'},
             'onError': 'stop', 'onPartial': 'stop'},
            {'id': 'archive', 'name': '按相对路径归档', 'method': 'file_compress',
             'args': {'items': '{{steps.search.outputPaths}}', 'format': 'zip',
                      'baseDir': '{{input.directory}}', 'outputDir': '{{input.outputDir}}',
                      'archiveName': '{{input.archiveName}}'}, 'onError': 'stop', 'onPartial': 'stop'},
        ],
    },
    {
        'id': 'builtin-duplicate-report',
        'name': '重复文件扫描 → 核对报告',
        'description': '按内容比较候选，完整扫描后导出 Excel 核对报告；排除报告目录，不删除来源文件。',
        'inputExample': {'directory': '', 'outputDir': '', 'extensions': [], 'recursive': True, 'limit': 5000},
        'steps': [
            {'id': 'scan', 'name': '比较重复内容', 'method': 'file_deduplicate',
             'args': {'directory': '{{input.directory}}', 'mode': 'content', 'extensions': '{{input.extensions}}',
                      'recursive': '{{input.recursive}}', 'limit': '{{input.limit}}',
                      'excludeDirectory': '{{input.outputDir}}'}, 'onError': 'stop', 'onPartial': 'stop'},
            {'id': 'report', 'name': '导出核对报告', 'method': 'file_deduplicate_report',
             'args': {'groups': '{{steps.scan.groups}}', 'summary': '{{steps.scan.summary}}',
                      'outputDir': '{{input.outputDir}}'}, 'onError': 'stop', 'onPartial': 'stop'},
        ],
    },
]


def _copy(value: Any) -> Any:
    return copy.deepcopy(value)


def _steps_signature(steps):
    # Preserve the exact hash used by existing run histories.
    return hashlib.sha256(json.dumps(steps, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class _WorkflowChanged(ValueError):
    pass


def _private_fields(value):
    """Inspect structured keys only. Paths, filenames and ordinary text are data."""
    pending = [value]
    while pending:
        record = pending.pop()
        if isinstance(record, (list, tuple)):
            pending.extend(item for item in record if isinstance(item, (dict, list, tuple)))
        elif isinstance(record, dict):
            for key, item in record.items():
                if item is None or item is False or item == '' or item == [] or item == {}:
                    continue
                name = str(key)
                if '/' not in name and '\\' not in name:
                    compact = re.sub(r'[\s._-]', '', name).casefold()
                    if _PRIVATE_FIELD.search(compact):
                        yield record, key, compact
                        continue
                if isinstance(item, (dict, list, tuple)):
                    pending.append(item)


def _reject_private_settings(value, location):
    found = next(_private_fields(value), None)
    if not found:
        return
    if found[2].endswith('redacttext'):
        raise ValueError(f'{location}含待永久遮盖的原文，请先清空该字段，再在 PDF 安全副本中单独处理')
    raise ValueError(f'{location}含非空敏感字段。工作流不会保存密码、令牌或其他凭据，'
                     '请先清空敏感字段再保存或导出，需要密码的操作请在对应工具中单独处理')


def _reject_template_reviews(workflow):
    """Keep manual OCR corrections out of new copies without changing old runs."""
    example = workflow.get('inputExample')
    if isinstance(example, dict) and example.get('reviewedPages'):
        raise ValueError('工作流输入示例含 OCR 校对原文，请先清空 reviewedPages 再保存或导出')
    for step in workflow.get('steps') or []:
        if not isinstance(step, dict) or not isinstance(step.get('args'), dict):
            continue
        args, method = step['args'], step.get('method')
        if method not in ('ocr_pdf', 'ocr_image', 'ocr_table'):
            continue
        if args.get('reviewedPages') or (method == 'ocr_table' and args.get('tables')):
            label = step.get('name') or step.get('id') or method
            raise ValueError(f'步骤「{label}」含 OCR 人工校对内容，请清空校对字段再保存或导出。'
                             '如需保留校对结果，请在识别工具中单独导出')


def _protect_step_history(step):
    """Do not mutate live outputs consumed by later steps or an existing saved run."""
    for record, key, _ in _private_fields(step.get('result')):
        record[key] = None
        step['resultRedacted'] = True


def _public_run(run):
    return _copy({key: value for key, value in run.items() if key != '_activeStep'})


def _recover_active_step(run, active):
    """Preserve the last bounded checkpoint if normal step finalization failed."""
    if (not isinstance(active, dict) or not active.get('id') or not isinstance(active.get('result'), dict)
            or not isinstance(run.setdefault('steps', []), list)
            or any(isinstance(step, dict) and step.get('id') == active['id'] for step in run['steps'])):
        return None
    recovered = _copy(active)
    canceled = run.get('status') == 'canceled'
    message = '未收到步骤的最终结果，已保留最后一次记录的进度，请核对输出目录'
    recovered.update(status='canceled' if canceled else 'interrupted', message=message, endedAt=run['endedAt'])
    # This is a periodic snapshot, never proof of a cooperative cancellation.
    recovered['result'].update(code=-1, success=False, partial=False, msg=message, errorCode='INTERRUPTED')
    _protect_step_history(recovered)
    run['steps'].append(recovered)
    return recovered


def _clean_id(value: Any, prefix: str) -> str:
    raw = re.sub(r'[^a-zA-Z0-9_-]+', '-', str(value or '')).strip('-')
    return raw[:80] or f'{prefix}-{uuid.uuid4().hex[:10]}'


def _recorded_input_count(result):
    """Empty legacy records mean unknown; they do not prove zero work occurred."""
    inputs = [item.get('input') for item in result.get('itemResults', []) if item.get('input')]
    if not inputs and (result.get('code') == 0 or result.get('success') is True):
        inputs = result.get('inputItems')
    if not isinstance(inputs, list) or not inputs:
        return None
    paths = {str(item.get('path') if isinstance(item, dict) else item) for item in inputs}
    return len(paths)


def _depends_on_rerun(value, rerun_ids):
    if isinstance(value, dict):
        return any(_depends_on_rerun(item, rerun_ids) for item in value.values())
    if isinstance(value, list):
        return any(_depends_on_rerun(item, rerun_ids) for item in value)
    if isinstance(value, str):
        for match in BINDING.finditer(value):
            parts = match.group(1).split('.')
            if parts[0] == 'steps' and (len(parts) == 1 or parts[1] in rerun_ids):
                return bool(rerun_ids)
    return False


def _resume_history(steps, runs, latest, input_signature):
    """An interrupted retry may not have reached independent, already completed steps."""
    lineage = [latest]
    required = {step['id'] for step in steps if step.get('enabled', True)}
    seen = {latest['id']}
    by_id = None
    while required:
        current = lineage[-1]
        required.difference_update(record['id'] for record in current.get('steps', []))
        parent_id = current.get('resumeOfRunId')
        if not required or not parent_id:
            break
        if by_id is None:
            by_id = {run['id']: run for run in runs if isinstance(run, dict) and run.get('id')}
        ancestor = by_id.get(parent_id)
        if (not ancestor or parent_id in seen or ancestor.get('workflowId') != latest['workflowId']
                or ancestor.get('stepsSignature') != latest['stepsSignature']
                or ancestor.get('inputSignature', input_signature) != input_signature):
            # A later retry may not have reached an unrelated successful branch.
            # Treating a deleted ancestor as an empty one would publish it again.
            raise ValueError('无法核对先前的运行记录')
        lineage.append(ancestor)
        seen.add(parent_id)
    selected, sources, origins = {}, {}, {}
    for run in reversed(lineage):
        records = {record['id']: record for record in run.get('steps', [])}
        changed = set()
        for step in steps:
            key = step['id']
            if key in records:
                selected[key], sources[key] = records[key], run['id']
                producer = records.get(files_producer(step))
                if producer and run.get('inputSignature') == input_signature and not producer.get('resultRedacted'):
                    origins[key] = producer.get('result')
                else:
                    origins.pop(key, None)
                if not records[key].get('reused') and step.get('enabled', True):
                    changed.add(key)
            elif _depends_on_rerun(step['args'], changed):
                # An older consumer cannot be restored if one of its producers
                # has since been regenerated, including through another consumer.
                if key in selected:
                    selected[key] = {**selected[key], '_dependencyRerun': True}
                changed.add(key)
    return _copy((selected, sources, origins))


class WorkflowMixin:
    """API mixin for persistent no-code automation."""

    _workflow_boot_lock = threading.Lock()

    def _workflow_ensure(self) -> None:
        if getattr(self, '_workflow_ready', False):
            return
        with self._workflow_boot_lock:
            if getattr(self, '_workflow_ready', False):
                return
            store_dir = Path(Config.appDataDir) / 'workflows'
            store_dir.mkdir(parents=True, exist_ok=True)
            self._workflow_store_path = store_dir / 'workflows.json'
            self._workflow_store = StateStore(Config.appDataDir)
            self._workflow_lock = threading.RLock()
            self._workflow_stop_event = threading.Event()
            self._workflow_thread = None
            self._workflow_watch_state: Dict[str, Dict[str, Any]] = {}
            self._workflow_data = self._workflow_load()
            self._workflow_generated_paths = set(self._workflow_data.get('generatedPaths', []))
            self._workflow_ready = True

    def _workflow_load(self) -> Dict[str, Any]:
        empty = {'schemaVersion': 1, 'workflows': [], 'schedules': [], 'watches': [], 'runs': []}
        payload = self._workflow_store.load('workflows', self._workflow_store_path, empty)
        if not isinstance(payload, dict):
            return empty
        for key in ('workflows', 'schedules', 'watches', 'runs'):
            if not isinstance(payload.get(key), list):
                payload[key] = []
        payload['schemaVersion'] = 1
        generated_paths = payload.get('generatedPaths')
        payload['generatedPaths'] = ([path for path in generated_paths if isinstance(path, str)]
                                     if isinstance(generated_paths, list) else [])
        interrupted = False
        for run in payload['runs']:
            if isinstance(run, dict) and run.get('status') == 'running':
                run.update(status='interrupted', endedAt=time.time())
                active = _recover_active_step(run, run.pop('_activeStep', None))
                if active and active.get('method') not in QUERY_METHODS:
                    generated = set(payload['generatedPaths'])
                    generated.update(os.path.abspath(asset['path']) for asset in active['result'].get('outputAssets') or []
                                     if isinstance(asset, dict) and isinstance(asset.get('path'), str) and asset['path'])
                    payload['generatedPaths'] = sorted(generated)[-10000:]
                interrupted = True
        # Older versions registered query source files as newly generated files.
        # Repair identities supported by retained history without touching files
        # or dropping paths also known to have been written by real operations.
        if not payload.get('querySourceExclusionFixed'):
            queried, generated = set(), set()
            for run in payload['runs']:
                if not isinstance(run, dict) or not isinstance(run.get('steps'), list):
                    continue
                for step in run.get('steps', []):
                    if not isinstance(step, dict):
                        continue
                    result = step.get('result')
                    if not isinstance(result, dict) or not isinstance(result.get('outputAssets'), list):
                        continue
                    identities = queried if step.get('method') in QUERY_METHODS else generated
                    identities.update(os.path.normcase(os.path.abspath(asset['path']))
                                      for asset in result['outputAssets']
                                      if isinstance(asset, dict) and isinstance(asset.get('path'), str) and asset['path'])
            sources = queried - generated
            payload['generatedPaths'] = [path for path in payload.get('generatedPaths', [])
                                         if os.path.normcase(os.path.abspath(path)) not in sources]
            payload['querySourceExclusionFixed'] = True
            interrupted = True
        if interrupted:
            self._workflow_store.save('workflows', payload)
        return payload

    def _workflow_persist_locked(self) -> None:
        self._workflow_data['generatedPaths'] = sorted(getattr(self, '_workflow_generated_paths', set()))[-10000:]
        self._workflow_store.save('workflows', self._workflow_data)

    @staticmethod
    def _workflow_validate_steps(steps: Any) -> List[Dict[str, Any]]:
        if not isinstance(steps, list) or not steps:
            raise ValueError('工作流至少需要一个步骤')
        clean: List[Dict[str, Any]] = []
        seen = set()
        for index, raw in enumerate(steps, 1):
            if not isinstance(raw, dict):
                raise ValueError(f'第 {index} 个步骤格式不正确')
            method = str(raw.get('method') or '').strip()
            if method not in WORKFLOW_METHODS:
                raise ValueError(f'第 {index} 个步骤方法不在安全白名单：{method}')
            step_id = _clean_id(raw.get('id') or f'step-{index}', 'step')
            if step_id in seen:
                raise ValueError(f'步骤 ID 重复：{step_id}')
            seen.add(step_id)
            args = raw.get('args') or {}
            if not isinstance(args, dict):
                raise ValueError(f'步骤 {step_id} 的参数必须是对象')
            _reject_private_settings(args, f'步骤 {step_id} 的参数')
            try:
                retry_count = max(0, min(int(raw.get('retryCount') or raw.get('retries') or 0), _MAX_STEP_RETRIES))
                retry_delay_value = float(raw.get('retryDelaySeconds') or 0)
                if not math.isfinite(retry_delay_value):
                    raise ValueError('重试延迟必须是有限数值')
                retry_delay = max(
                    0.0,
                    min(retry_delay_value, _MAX_RETRY_DELAY_SECONDS),
                )
            except (TypeError, ValueError) as exc:
                raise ValueError(f'步骤 {step_id} 的重试配置无效') from exc
            clean.append({
                'id': step_id,
                'name': str(raw.get('name') or method)[:120],
                'method': method,
                'args': _copy(args),
                **({'enabled': False} if raw.get('enabled') is False else {}),
                'onError': 'continue' if raw.get('onError') == 'continue' else 'stop',
                'onPartial': 'stop' if raw.get('onPartial') == 'stop' else 'continue',
                'retryCount': retry_count,
                'retryDelaySeconds': retry_delay,
            })
        return clean

    @staticmethod
    def _workflow_input(value: Any, *, save_as='') -> dict:
        if value is None:
            return {}
        if not isinstance(value, dict):
            raise ValueError('工作流输入必须是对象')
        if save_as:
            _reject_private_settings(value, save_as)
        return _copy(value)

    @staticmethod
    def _workflow_find(items: Iterable[Dict[str, Any]], item_id: str) -> Dict[str, Any] | None:
        return next((item for item in items if isinstance(item, dict) and str(item.get('id')) == item_id), None)

    def workflow_methods(self):
        return api_success(methods=sorted(WORKFLOW_METHODS))

    def workflow_templates(self):
        return api_success(templates=_copy(BUILTIN_WORKFLOWS))

    def workflow_preflight(self, options: Dict | None = None):
        """Validate a prospective manual run without touching workflow state or files."""
        try:
            from api.core.workflow_preflight import preflight
            report = preflight({} if options is None else options, self._workflow_validate_steps)
            return api_success('预检完成' if report['valid'] else '预检发现问题', **report)
        except Exception:
            return api_error('检查配置失败，请核对参数的数据结构', errorCode='PREFLIGHT_ERROR')

    def workflow_list(self):
        try:
            self._workflow_ensure()
            with self._workflow_lock:
                snapshot = dict(
                    workflows=[_copy(item) for item in self._workflow_data['workflows'] if isinstance(item, dict)],
                    schedules=[_copy(item) for item in self._workflow_data['schedules'] if isinstance(item, dict)],
                    watches=[_copy(item) for item in self._workflow_data['watches'] if isinstance(item, dict)],
                    runs=[_public_run(run) for run in self._workflow_data['runs'] if isinstance(run, dict)],
                    running=bool(self._workflow_thread and self._workflow_thread.is_alive()),
                )
            # The task index owns a separate lock. Never take it under the workflow lock.
            links = getattr(self, '_workflow_task_index', lambda: {})()
            return api_success(**snapshot, runTaskIds=links)
        except Exception as exc:
            return api_error(f'读取工作流失败：{exc}')

    def workflow_runs_export(self, options: Dict | None = None):
        """Export the selected runs to a user-chosen directory, independent of webview downloads."""
        try:
            from api.core.task_history import export_workflow_runs
            self._workflow_ensure()
            options = options or {}
            ids = options.get('ids')
            if not isinstance(ids, list) or not ids:
                return api_error('请选择运行记录')
            requested = set(map(str, ids))
            with self._workflow_lock:
                runs = [_public_run(run) for run in self._workflow_data['runs'] if str(run.get('id')) in requested]
            if len(runs) != len(requested):
                return api_error('部分运行记录已变更，请刷新后重新导出')
            _reject_private_settings(runs, '所选旧运行记录')
            result = export_workflow_runs(options.get('outputDir'), options.get('format'), runs)
            return api_success('运行记录已导出', **result)
        except Exception as exc:
            return api_error(f'导出运行记录失败：{exc}')

    def workflow_runs_clear(self, options: Dict | None = None):
        """Preview or clear selected completed workflow run records."""
        try:
            self._workflow_ensure()
            options = options or {}
            raw_statuses = options.get('statuses') if options.get('statuses') is not None else options.get('status')
            statuses_supplied = raw_statuses is not None
            if isinstance(raw_statuses, str):
                raw_statuses = [item.strip() for item in raw_statuses.split(',') if item.strip()]
            finished = {'success', 'failed', 'partial', 'canceled', 'interrupted'}
            statuses = {str(item) for item in (raw_statuses if statuses_supplied else ('success', 'failed'))} & finished
            if not statuses:
                return api_error('请选择已结束的运行状态')
            ids_supplied = options.get('ids') is not None
            raw_ids = options.get('ids') or []
            if isinstance(raw_ids, str):
                raw_ids = [raw_ids]
            ids = {str(item) for item in raw_ids if str(item).strip()}
            workflow_id = str(options.get('workflowId') or '')
            trigger = str(options.get('trigger') or '')
            try:
                before = float(options.get('before') or 0)
            except (TypeError, ValueError):
                return api_error('清理时间无效')
            with self._workflow_lock:
                removable = []
                for run in self._workflow_data['runs']:
                    run_id = str(run.get('id') or '')
                    if run.get('status') not in statuses:
                        continue
                    if ids_supplied and run_id not in ids:
                        continue
                    if workflow_id and str(run.get('workflowId') or '') != workflow_id:
                        continue
                    if trigger and trigger not in str(run.get('trigger') or ''):
                        continue
                    ended_at = run.get('endedAt') or run.get('startedAt') or 0
                    if before and (not isinstance(ended_at, (int, float)) or ended_at >= before):
                        continue
                    removable.append(run_id)
                removable_set = set(removable)
                remaining = [run for run in self._workflow_data['runs'] if str(run.get('id') or '') not in removable_set]
                if options.get('dryRun'):
                    linked = sum(run.get('resumeOfRunId') in removable_set for run in remaining)
                    return api_success('运行记录清理预览已生成', removableCount=len(removable),
                                       removableIds=removable, linkedRunCount=linked)
                old_runs = self._workflow_data['runs']
                self._workflow_data['runs'] = remaining
                try:
                    self._workflow_persist_locked()
                except Exception:
                    self._workflow_data['runs'] = old_runs
                    raise
            return api_success(
                f'已清除 {len(removable)} 条工作流运行记录',
                removedCount=len(removable),
                removedIds=removable,
            )
        except Exception as exc:
            return api_error(f'清理工作流运行记录失败：{exc}')

    def workflow_save(self, options: Dict | None = None):
        try:
            self._workflow_ensure()
            options = options or {}
            workflow_id = _clean_id(options.get('id'), 'workflow')
            if workflow_id.startswith('builtin-'):
                workflow_id = f'workflow-{uuid.uuid4().hex[:10]}'
            workflow = {
                'id': workflow_id,
                'name': str(options.get('name') or '未命名工作流').strip()[:120],
                'description': str(options.get('description') or '').strip()[:500],
                'enabled': bool(options.get('enabled', True)),
                'steps': self._workflow_validate_steps(options.get('steps')),
                'inputExample': self._workflow_input(options.get('inputExample'), save_as='工作流输入示例'),
                'updatedAt': time.time(),
            }
            _reject_template_reviews(workflow)
            validate_step_dependencies(workflow['steps'])
            if options.get('validateArguments'):
                for step in workflow['steps']:
                    if not step.get('enabled', True):
                        continue
                    problems = validate_operation_args(step['method'], step['args'])
                    if problems:
                        return api_error(f'{step["name"]}：{problems[0]}', errorCode='INVALID_ARGUMENT')
            with self._workflow_lock:
                workflows = self._workflow_data['workflows']
                current = self._workflow_find(workflows, workflow_id)
                original_revision = options.get('expectedUpdatedAt')
                if original_revision is not None and (not current or current.get('updatedAt') != original_revision):
                    return api_error('工作流已在其他位置变更，请重新载入或另存为副本', errorCode='WORKFLOW_CONFLICT')
                workflow['createdAt'] = (current or {}).get('createdAt') or workflow['updatedAt']
                self._workflow_data['workflows'] = (
                    [workflow if entry is current else entry for entry in workflows] if current else [workflow, *workflows])
                try:
                    self._workflow_persist_locked()
                except Exception:
                    self._workflow_data['workflows'] = workflows
                    raise
            return api_success('工作流已保存', workflow=_copy(workflow))
        except Exception as exc:
            return api_error(f'保存工作流失败：{exc}')

    def workflow_create_from_template(self, options: Dict | None = None):
        options = options or {}
        template_id = str(options.get('templateId') or '')
        template = self._workflow_find(BUILTIN_WORKFLOWS, template_id)
        if not template:
            return api_error('模板不存在')
        payload = _copy(template)
        payload.pop('id', None)
        payload['name'] = str(options.get('name') or template['name'])
        return self.workflow_save(payload)

    def workflow_bundle_export(self, options: Dict | None = None):
        """Export reusable workflow definitions without schedules, watches or run history."""
        try:
            self._workflow_ensure()
            options = options or {}
            ids_supplied = options.get('ids') is not None
            raw_ids = options.get('ids') or []
            if isinstance(raw_ids, str):
                raw_ids = [raw_ids]
            selected_ids = {str(item) for item in raw_ids if str(item).strip()}
            if ids_supplied and not selected_ids:
                return api_error('请选择至少一个要导出的工作流')
            with self._workflow_lock:
                selected = [
                    _copy(item)
                    for item in self._workflow_data['workflows']
                    if not ids_supplied or str(item.get('id')) in selected_ids
                ]
            if not selected:
                return api_error('没有可导出的工作流')
            for item in selected:
                label = item.get('name') or item.get('id')
                _reject_template_reviews(item)
                _reject_private_settings(item.get('steps'), f'旧工作流「{label}」的步骤')
                _reject_private_settings(item.get('inputExample'), f'旧工作流「{label}」的输入示例')
            output_raw = str(options.get('outputDir') or Config.downloadDir or (Path(Config.appDataDir) / 'exports'))
            output_dir = Path(output_raw).expanduser().resolve()
            output_dir.mkdir(parents=True, exist_ok=True)
            timestamp = time.strftime('%Y%m%d_%H%M%S')
            target = output_dir / f'PPX_workflows_{timestamp}.json'
            if len(selected) > _MAX_BUNDLE_WORKFLOWS:
                return api_error(f'单个模板包最多可包含 {_MAX_BUNDLE_WORKFLOWS} 个工作流，请分批导出')
            workflows = []
            for item in selected:
                workflows.append({
                    'id': item.get('id'),
                    'name': item.get('name'),
                    'description': item.get('description'),
                    'enabled': item.get('enabled', True),
                    'steps': item.get('steps') or [],
                    'inputExample': item.get('inputExample') or {},
                })
            bundle = {
                'type': _WORKFLOW_BUNDLE_TYPE,
                'schemaVersion': 1,
                'appVersion': Config.appVersion,
                'exportedAt': time.time(),
                'workflows': workflows,
            }
            from api.core.outputs import write_output
            data = json.dumps(bundle, ensure_ascii=False, indent=2).encode('utf-8')
            if len(data) > _MAX_BUNDLE_BYTES:
                data = json.dumps(bundle, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            if len(data) > _MAX_BUNDLE_BYTES:
                return api_error('模板包超过导入上限 2 MB，请分批导出或缩小示例数据')
            final = write_output(target, lambda path: path.write_bytes(data))
            return api_success('工作流模板包已导出', output=str(final), workflowCount=len(workflows))
        except Exception as exc:
            return api_error(f'导出工作流模板包失败：{exc}')

    def workflow_bundle_import(self, options: Dict | None = None):
        """Validate and import a versioned local workflow bundle."""
        try:
            self._workflow_ensure()
            options = options or {}
            source = Path(str(options.get('filePath') or '')).expanduser().resolve()
            if not source.is_file() or source.suffix.lower() != '.json':
                return api_error('请选择 PPX 工作流 JSON 模板包')
            if source.stat().st_size > _MAX_BUNDLE_BYTES:
                return api_error('工作流模板包超过 2 MB 安全上限')
            bundle = json.loads(source.read_text(encoding='utf-8'))
            if not isinstance(bundle, dict) or bundle.get('type') != _WORKFLOW_BUNDLE_TYPE:
                return api_error('不是有效的 PPX 工作流模板包')
            if int(bundle.get('schemaVersion') or 0) != 1:
                return api_error('工作流模板包版本不受支持')
            raw_workflows = bundle.get('workflows')
            if not isinstance(raw_workflows, list) or not raw_workflows:
                return api_error('模板包不包含工作流')
            if len(raw_workflows) > _MAX_BUNDLE_WORKFLOWS:
                return api_error(f'单次最多导入 {_MAX_BUNDLE_WORKFLOWS} 个工作流')

            with self._workflow_lock:
                used_ids = {str(item.get('id')) for item in self._workflow_data['workflows']}
                imported = []
                renamed = 0
                now = time.time()
                for index, raw in enumerate(raw_workflows, 1):
                    if not isinstance(raw, dict):
                        raise ValueError(f'第 {index} 个工作流格式不正确')
                    workflow_id = _clean_id(raw.get('id'), 'workflow')
                    if workflow_id.startswith('builtin-') or workflow_id in used_ids:
                        workflow_id = f'workflow-{uuid.uuid4().hex[:10]}'
                        renamed += 1
                    used_ids.add(workflow_id)
                    input_example = raw.get('inputExample') or {}
                    if not isinstance(input_example, dict):
                        raise ValueError(f'第 {index} 个工作流的输入示例必须是对象')
                    imported.append({
                        'id': workflow_id,
                        'name': str(raw.get('name') or f'导入工作流 {index}').strip()[:120],
                        'description': str(raw.get('description') or '').strip()[:500],
                        'enabled': bool(raw.get('enabled', True)),
                        'steps': self._workflow_validate_steps(raw.get('steps')),
                        'inputExample': self._workflow_input(input_example, save_as=f'第 {index} 个工作流的输入示例'),
                        'createdAt': now,
                        'updatedAt': now,
                    })
                    _reject_template_reviews(imported[-1])
                previous_workflows = self._workflow_data['workflows']
                self._workflow_data['workflows'] = imported + previous_workflows
                try:
                    self._workflow_persist_locked()
                except Exception:
                    self._workflow_data['workflows'] = previous_workflows
                    raise
            return api_success(
                f'已导入 {len(imported)} 个工作流',
                workflows=_copy(imported),
                importedCount=len(imported),
                renamedCount=renamed,
            )
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            return api_error(f'导入工作流模板包失败：{exc}')
        except Exception as exc:
            return api_error(f'导入工作流模板包失败：{exc}')

    def workflow_delete(self, options: Dict | str | None = None):
        try:
            self._workflow_ensure()
            workflow_id = str(options.get('id') if isinstance(options, dict) else options or '')
            with self._workflow_lock:
                before = len(self._workflow_data['workflows'])
                self._workflow_data['workflows'] = [item for item in self._workflow_data['workflows'] if item.get('id') != workflow_id]
                if len(self._workflow_data['workflows']) == before:
                    return api_error('工作流不存在')
                self._workflow_data['schedules'] = [item for item in self._workflow_data['schedules'] if item.get('workflowId') != workflow_id]
                self._workflow_data['watches'] = [item for item in self._workflow_data['watches'] if item.get('workflowId') != workflow_id]
                self._workflow_persist_locked()
            return api_success('工作流及其触发器已删除')
        except Exception as exc:
            return api_error(f'删除工作流失败：{exc}')

    @staticmethod
    def _workflow_result_ok(result: Any) -> bool:
        return isinstance(result, dict) and (result.get('code') == 0 or result.get('success') is True)

    def _workflow_execute_step(self, step: Dict[str, Any], context: Dict[str, Any], previous=None, *, run_id=None):
        method = step['method']
        generates_files = method not in QUERY_METHODS
        step_started = time.time()
        attempts = []
        result: Any = None
        ok = False
        canceled = False
        resume_info = {'processedInputCount': None, 'retainedInputCount': None,
                       'retainedOutputCount': None} if previous else None
        parent_context = current_context() or TaskContext()
        offset = len(parent_context.input_items), len(parent_context.item_results)
        carry = previous
        processed = set()
        last_save = 0.0
        workdir = None

        def save_progress():
            message = '应用退出前步骤尚未完成，已记录的成功项可在续跑时保留'
            snapshot = interrupted_result(None, child_context, message, canceled=True)
            if batch:
                snapshot = batch.merge(carry, snapshot, canceled=True)
            snapshot['errorCode'] = 'INTERRUPTED'
            active = {
                'id': step['id'], 'name': step['name'], 'method': method,
                'startedAt': step_started, 'status': 'interrupted', 'message': message,
                'result': _copy(snapshot), 'attemptCount': attempt_index + 1, 'attempts': _copy(attempts),
            }
            if workdir:
                active['workdirSignature'] = workdir
            _protect_step_history(active)
            publish_step_rows(parent_context, offset, step['id'], active['result'])
            if run_id:
                with self._workflow_lock:
                    stored = self._workflow_find(self._workflow_data['runs'], run_id)
                    if stored:
                        # Persist a recoverable in-flight step separately. It becomes
                        # history only if the app exits before the real step commits.
                        stored['_activeStep'] = active
                        self._workflow_store.save_record('workflows', 'runs', stored, self._workflow_store_path)

        def report_step(payload):
            nonlocal last_save
            asset = payload.get('outputAsset')
            versions = payload.pop('markdownImageVersions', None)
            if asset:
                if not parent_context.add_output(asset):
                    return
                if generates_files:
                    primary = Path(asset['path']).resolve()
                    images = (published_images(primary, asset.get('markdownImageSignature'), versions)
                              if versions and method == 'format_center_convert' else {})
                    with self._workflow_lock:
                        self._workflow_generated_paths.add(str(primary))
                        if images:
                            self._workflow_register_images(primary.parent / 'images', images)
            # Save the input manifest and first completed item promptly. Large
            # batches then share checkpoints instead of rewriting history per file.
            if 'inputItems' in payload or 'itemResult' in payload or 'itemResults' in payload:
                now = time.monotonic()
                if 'inputItems' in payload or len(child_context.item_results) == 1 or now - last_save >= 0.5:
                    save_progress()
                    last_save = time.monotonic()
                payload = {key: value for key, value in payload.items()
                           if key not in {'inputItems', 'inputMoment', 'itemResult', 'itemResults'}}
            if payload:
                parent_context.emit(**payload)

        try:
            resolved = _resolve(step['args'], context)
            handler = getattr(self, method, None)
            if method not in WORKFLOW_METHODS or not callable(handler):
                raise ValueError(f'步骤方法不可用：{method}')
            if any(walk_bindings(step['args'])):
                # Producers may return a different type than the editor could
                # infer. In particular the string "false" must never enable a
                # recursive rename. Check before retry preparation changes inputs.
                problems = validate_operation_args(method, resolved, allow_bindings=False)
                if problems:
                    raise ValueError(f'运行参数有误：{problems[0]}')
            workdir = relative_workdir(method, resolved)
            retry_count = int(step.get('retryCount') or 0)
            retry_delay = float(step.get('retryDelaySeconds') or 0)
            for attempt_index in range(retry_count + 1):
                checkpoint()
                args = dict(resolved)
                if attempt_index:
                    reason = replay_issue(method, args, carry, 'failed', inspect_sources=method in EXPORT_METHODS)
                    if reason:
                        result = {**carry, 'msg': reason}
                        break
                batch = ResumeBatch.prepare(method, args, carry)
                if batch:
                    batch.check_outputs()
                if resume_info is not None and not attempt_index:
                    resume_info['retainedInputCount'] = batch.retained_count(carry) if batch else 0
                if batch and batch.finished:
                    # Cancellation may arrive after the final item was published.
                    # An empty batch must never fall back to a fresh directory scan.
                    if (not self._workflow_result_ok(carry)
                            and carry.get('errorCode') not in {'CANCELED', 'INTERRUPTED', 'OUTPUT_CHANGED'}):
                        # A post-processing failure (e.g. saving a journal) is still an error.
                        result = carry
                    else:
                        result = batch.merge(carry, carry)
                    ok = self._workflow_result_ok(result)
                    if resume_info is not None and not attempt_index:
                        resume_info['processedInputCount'] = 0
                    break
                attempt_started = time.time()
                child_context = TaskContext(cancel=parent_context.cancel, callback=report_step)
                result = None
                try:
                    if (method in CHECK_BEFORE_REPLAY
                            and (method == 'document_index_build' or not args.get('dryRun', method == 'image_batch_rename'))):
                        # A crash during extraction or before a directory scan records
                        # its inputs must not look like a step that never started.
                        save_progress()
                    if getattr(self, '_host', None) and method.startswith(ISOLATED_PREFIXES):
                        result = run_in_worker(method, [args], child_context)
                    else:
                        with task_context(child_context):
                            result = handler(args)
                    if not isinstance(result, dict):
                        raise ValueError('步骤没有返回有效的结果')
                    result.setdefault('itemResults', child_context.item_results)
                    result.setdefault('inputItems', child_context.input_items)
                    merge_publications(result, child_context.outputs)
                    if child_context.input_moment:
                        result.setdefault('moment', child_context.input_moment)
                    # Commit a completed step before honoring a late stop. A
                    # cooperative worker can also report cancellation as data.
                    if (not self._workflow_result_ok(result) or result.get('partial')
                            or result.get('stopped') or result.get('canceled')):
                        checkpoint()
                except TaskCancelled as exc:
                    canceled = True
                    result = interrupted_result(result, child_context, str(exc), canceled=True)
                    result['errorCode'] = getattr(exc, 'error_code', None) or result['errorCode']
                except Exception as exc:
                    result = interrupted_result(result, child_context, str(exc))
                    result['errorCode'] = getattr(exc, 'error_code', None) or result['errorCode']
                attempt_ok = self._workflow_result_ok(result)
                if resume_info is not None:
                    if batch and method == 'document_index_build' and 'indexed' in result:
                        processed.update(batch.inputs)
                    processed.update(item['input'] for item in result.get('itemResults', []) if item.get('input'))
                    resume_info['processedInputCount'] = len(processed) or _recorded_input_count(result)
                attempts.append({
                    'attempt': attempt_index + 1,
                    'status': 'canceled' if canceled else 'success' if attempt_ok else 'failed',
                    'message': str(result.get('msg') or result.get('message') or ''),
                    'startedAt': attempt_started,
                    'endedAt': time.time(),
                })
                if batch:
                    result = batch.merge(carry, result, canceled=canceled)
                elif not canceled and not attempt_ok and any(
                        item.get('status') == 'success' for item in result.get('itemResults', [])):
                    # An unexpected exit after some complete items may bypass the
                    # operation's normal partial-result aggregation.
                    incomplete = ResumeBatch.prepare(method, dict(resolved), result)
                    if incomplete and not incomplete.finished:
                        result = ResumeBatch(method, incomplete.inputs, {}).merge({}, result)
                ok = self._workflow_result_ok(result)
                if canceled or attempt_ok:
                    break
                carry = result
                if attempt_index < retry_count and retry_delay:
                    active_context = current_context()
                    if active_context:
                        active_context.cancel.wait(retry_delay)
                        checkpoint()
                    else:
                        time.sleep(retry_delay)
            if not canceled and result.get('outputAssets') and outputs_missing(result):
                # Keep the published manifest. Losing it here would allow a
                # subsequent retry to repeat the whole export.
                result = {**result, 'code': -1, 'success': False, 'partial': False, 'errorCode': 'OUTPUT_CHANGED',
                          'msg': '步骤结果文件已变化、移动或删除，请检查输出目录后重新运行工作流'}
                ok = False
            if generates_files and result.get('outputAssets'):
                # A mapped drive can go offline while resolving a path. Keep
                # editing, stopping and other workflow history reads available.
                generated = {str(Path(asset['path']).resolve()) for asset in result['outputAssets']}
                with self._workflow_lock:
                    self._workflow_generated_paths.update(generated)
        except TaskCancelled as exc:
            canceled = True
            ok = False
            evidence = result if isinstance(result, dict) else carry
            result = interrupted_result(evidence, None, str(exc), canceled=True)
            if (evidence or {}).get('errorCode') == 'INTERRUPTED' or getattr(exc, 'error_code', None) == 'INTERRUPTED':
                result['errorCode'] = 'INTERRUPTED'
            attempts.append({'attempt': len(attempts) + 1, 'status': 'canceled', 'message': str(exc),
                             'startedAt': step_started, 'endedAt': time.time()})
        except Exception as exc:
            ok = False
            evidence = result if isinstance(result, dict) else carry
            if getattr(exc, 'error_code', None) == 'INTERRUPTED' or (evidence or {}).get('errorCode') == 'INTERRUPTED':
                result = interrupted_result(evidence, None, str(exc))
                result['errorCode'] = 'INTERRUPTED'
            elif method in EXPORT_METHODS and isinstance(evidence, dict):
                result = {**evidence, 'code': -1, 'success': False, 'partial': False, 'msg': str(exc),
                          'errorCode': 'EXPORT_REVIEW_REQUIRED'}
            else:
                result = {'code': -1, 'msg': str(exc)}
            attempts.append({
                'attempt': 1,
                'status': 'failed',
                'message': str(exc),
                'startedAt': step_started,
                'endedAt': time.time(),
            })

        message = (
            str(result.get('msg') or result.get('message') or '')
            if isinstance(result, dict)
            else ''
        )
        if resume_info is not None:
            # A query always describes the new scan, even when the paths are identical.
            old_paths = {asset['path'] for asset in previous.get('outputAssets', [])}
            current_paths = {asset['path'] for asset in result.get('outputAssets', [])}
            resume_info['retainedOutputCount'] = len(old_paths & current_paths) if generates_files else 0
        step_run = {
            'id': step['id'],
            'name': step['name'],
            'method': step['method'],
            'status': 'canceled' if canceled else 'partial' if ok and result.get('partial') else 'success' if ok else 'failed',
            'message': message,
            'startedAt': step_started,
            'endedAt': time.time(),
            'result': _copy(result),
            'attemptCount': len(attempts),
            'attempts': attempts,
        }
        if resume_info is not None:
            step_run['resumeInfo'] = resume_info
        if workdir:
            step_run['workdirSignature'] = workdir
        return step_run, result, ok

    def _workflow_for_run(self, options):
        self._workflow_ensure()
        if not isinstance(options, dict):
            raise ValueError('工作流运行参数应为对象')
        workflow_id = str(options.get('id') or options.get('workflowId') or '')
        with self._workflow_lock:
            current = self._workflow_find(self._workflow_data['workflows'], workflow_id)
            if not current:
                raise ValueError('工作流不存在，请先从模板创建或保存')
            workflow = _copy(current)
        if not workflow.get('enabled', True):
            raise ValueError('工作流已停用')
        signature = _steps_signature(workflow['steps'])
        expected = options.get('expectedUpdatedAt')
        if expected is not None and workflow.get('updatedAt') != expected:
            raise _WorkflowChanged('工作流在提交前已修改，请核对当前配置后重新运行')
        if options.get('_queuedStepsSignature', signature) != signature:
            raise _WorkflowChanged('工作流步骤已修改，未使用原输入执行新步骤。请核对后重新运行')
        return workflow, signature

    def _workflow_queue_args(self, options):
        # Only the step digest is persisted with the task. Do not duplicate
        # the workflow definition and its operational arguments in history.
        payload = _copy(options)
        _, signature = self._workflow_for_run(payload)
        payload.pop('expectedUpdatedAt', None)
        payload['_queuedStepsSignature'] = signature
        return payload

    def workflow_run(self, options: Dict | None = None):
        options = options or {}
        try:
            workflow, signature = self._workflow_for_run(options)
            workflow_id = workflow['id']
        except _WorkflowChanged as exc:
            return api_error(str(exc), errorCode='WORKFLOW_CHANGED')
        except ValueError as exc:
            return api_error(str(exc))
        try:
            validate_step_dependencies(workflow['steps'])
            input_data = self._workflow_input(options.get('input'))
            watch_data = self._workflow_input(options.get('watch'))
        except ValueError as exc:
            return api_error(str(exc))
        input_signature = hashlib.sha256(json.dumps([input_data, watch_data], sort_keys=True,
                                                    ensure_ascii=False, default=str).encode()).hexdigest()
        resume_steps = {}
        resume_sources = {}
        dependent_batches = {}
        if options.get('_resumeRunId'):
            with self._workflow_lock:
                previous_run = self._workflow_find(self._workflow_data['runs'], options['_resumeRunId'])
                if not previous_run or previous_run.get('workflowId') != workflow_id:
                    return api_error('找不到可续跑的工作流记录，请在工作流中核对后重新运行',
                                     errorCode='WORKFLOW_HISTORY_INCOMPLETE')
                if previous_run.get('status') == 'running':
                    return api_error('工作流仍在执行，请在结束后重试')
                if previous_run.get('stepsSignature') != signature:
                    return api_error('工作流步骤已修改，请使用当前版本重新运行', errorCode='WORKFLOW_CHANGED')
                if previous_run.get('inputSignature', input_signature) != input_signature:
                    return api_error('工作流输入已修改，请使用当前输入重新运行', errorCode='WORKFLOW_CHANGED')
                try:
                    resume_steps, resume_sources, prior_inputs = _resume_history(
                        workflow['steps'], self._workflow_data['runs'], previous_run, input_signature)
                except (AttributeError, KeyError, TypeError, ValueError):
                    return api_error('工作流历史步骤不完整，无法核对续跑范围，请使用当前配置重新运行',
                                     errorCode='WORKFLOW_HISTORY_INCOMPLETE')
                unfinished = (len(previous_run.get('steps', [])) if previous_run.get('status') == 'interrupted'
                              and 'inputSignature' not in previous_run else None)
            # Only validate results that will be reused. Queries describe source files
            # and can be refreshed. Dependent branches will consume the new results.
            rerun_ids = set()
            known = {'input': input_data, 'watch': watch_data, 'steps': {}}
            producers = {}
            for index, step in enumerate(workflow['steps']):
                if not step.get('enabled', True):
                    continue
                prior = resume_steps.get(step['id'])
                if prior and (not isinstance(prior.get('result'), dict) or not isinstance(prior.get('status'), str)):
                    return api_error(f'步骤「{step["name"]}」的历史记录不完整，请重新运行工作流',
                                     errorCode='WORKFLOW_HISTORY_INCOMPLETE')
                if prior and prior['status'] == 'success' and prior['result'].get('partial'):
                    prior['status'] = 'partial'
                changed = bool((prior and prior.get('_dependencyRerun')) or _depends_on_rerun(step['args'], rerun_ids))
                if (prior and not changed and prior.get('workdirSignature')
                        and prior['workdirSignature'] != directory_signature()):
                    return api_error(f'步骤「{step["name"]}」使用相对路径，工作目录已改变，请核对文件后重新运行')
                if prior and (prior['status'] != 'success' or changed):
                    existing = {**prior['result'], '_dependencyRerun': changed}
                    # A regenerated duplicate report is one generated workbook,
                    # never a directory or a variable list of search matches.
                    if changed and step['method'] == 'file_compress':
                        existing['_generatedReport'] = any(
                            producer['method'] == 'file_deduplicate_report'
                            and producer['id'] in rerun_ids
                            and step['args'].get('items') == '{{steps.' + producer['id'] + '.outputPaths}}'
                            for producer in workflow['steps'][:index]
                        )
                    replay_args = step['args']
                    if changed and has_mapped_outputs(step['method'], step['args'], existing):
                        try:
                            dependent_batches[step['id']] = DependentBatch.plan(
                                step, prior, prior_inputs.get(step['id']), producers, known)
                        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError) as exc:
                            return api_error(f'步骤「{step["name"]}」{dependency_review(existing, exc)}')
                        # Do not waive any normal replay safeguards. The verified
                        # subset can be treated as the original per-file export.
                        existing['_dependencyRerun'] = False
                    if not changed and (step['method'] in EXPORT_METHODS
                                        or step['method'] in {'document_index_build', 'file_compress'}):
                        # Resolve only against the user input and already verified,
                        # reusable producers. A new scan cannot stand in for the old list.
                        try:
                            replay_args = _resolve(replay_args, known)
                        except ValueError:
                            return api_error(f'步骤「{step["name"]}」缺少原始输入清单，请核对后重新运行')
                        if step['method'] == 'format_center_convert':
                            try:
                                # Check before another step publishes anything.
                                # The worker rechecks its narrowed list on dispatch.
                                ResumeBatch.prepare(step['method'], dict(replay_args), existing)
                            except (ValueError, RuntimeError, OSError, TypeError, KeyError, AttributeError) as exc:
                                return api_error(f'步骤「{step["name"]}」无法对应原有转换清单，请核对输入和目标格式。{exc}')
                    reason = replay_issue(step['method'], replay_args, existing, prior['status'], inspect_sources=True)
                elif not prior and index == unfinished:
                    reason = replay_issue(step['method'], step['args'], {}, 'interrupted', inspect_sources=True)
                else:
                    reason = ''
                if reason:
                    return api_error(f'步骤「{step["name"]}」无法直接续跑，{reason}')
                if not prior or changed:
                    if step['id'] in dependent_batches:
                        producers[step['id']] = (prior, None)
                    rerun_ids.add(step['id'])
                    continue
                if prior.get('resultRedacted'):
                    return api_error('旧结果含未保存的敏感字段，请重新提供输入并运行工作流')
                try:
                    prior['result'] = saved_result(step['method'], prior.get('result'))
                except (OSError, ValueError, TypeError):
                    return api_error('无法核对旧步骤的结果文件，请重新运行工作流')
                if outputs_missing(prior['result']):
                    if step['method'] not in QUERY_METHODS:
                        return api_error('先前的结果文件内容已变化，或文件已移动或删除，请重新运行工作流')
                    prior['status'] = 'refresh'
                if prior['status'] != 'success':
                    rerun_ids.add(step['id'])
                    producers[step['id']] = (prior, step['args'])
                else:
                    known['steps'][step['id']] = prior['result']
                    producers[step['id']] = (prior, None)

        run_id = uuid.uuid4().hex
        started_at = time.time()
        run = {
            'id': run_id,
            'workflowId': workflow_id,
            'workflowName': workflow.get('name'),
            'trigger': str(options.get('trigger') or 'manual'),
            'status': 'running',
            'startedAt': started_at,
            'endedAt': None,
            'steps': [],
            'stepsSignature': signature,
            'inputSignature': input_signature,
        }
        if options.get('_resumeRunId'):
            run['resumeOfRunId'] = str(options['_resumeRunId'])
        with self._workflow_lock:
            self._workflow_data['runs'].insert(0, _copy(run))
            try:
                self._workflow_persist_locked()
            except Exception:
                self._workflow_data['runs'].pop(0)
                return api_error('无法保存运行记录，工作流尚未开始，请检查存储空间和写入权限',
                                 errorCode='WORKFLOW_SAVE_FAILED')

        context = {'input': input_data, 'watch': watch_data, 'steps': {}}
        failed = False
        partial = False
        interruption = ''
        rerun_ids = set()
        task = current_context()
        try:
            if task:
                task.emit(workflowRunId=run_id)
            for step_index, step in enumerate(workflow['steps']):
                offset = (len(task.input_items), len(task.item_results)) if task else (0, 0)
                enabled = step.get('enabled', True)
                action = '执行' if enabled else '跳过'
                report_progress(step_index, len(workflow['steps']), f'{action}步骤：{step["name"]}')
                previous = resume_steps.get(step['id']) if enabled else None
                dependent = dependent_batches.get(step['id'])
                dependency_rerun = bool(previous and (previous.get('_dependencyRerun')
                                                       or _depends_on_rerun(step['args'], rerun_ids)))
                if not enabled:
                    now = time.time()
                    result, ok = {}, True
                    step_run = {'id': step['id'], 'name': step['name'], 'method': step['method'],
                                'status': 'skipped', 'message': '步骤已停用', 'result': {},
                                'startedAt': now, 'endedAt': now, 'attemptCount': 0, 'attempts': []}
                elif previous and previous['status'] == 'success' and not dependency_rerun:
                    step_run, result, ok = {**previous, 'reused': True, 'resumeInfo': {
                        'processedInputCount': 0, 'retainedInputCount': _recorded_input_count(previous['result']),
                        'retainedOutputCount': len({asset['path'] for asset in previous['result']['outputAssets']}) if 'outputAssets' in previous['result'] else None,
                    }}, _copy(previous['result']), True
                    # Independent earlier steps may have run for minutes since
                    # preflight. Verify the saved files at the point of reuse.
                    if outputs_missing(result):
                        message = '先前的结果文件在续跑期间发生变化，请核对后重新运行工作流'
                        result.update(code=-1, success=False, partial=False, errorCode='OUTPUT_CHANGED', msg=message)
                        step_run.update(status='failed', result=_copy(result), reused=False, message=message)
                        step_run['resumeInfo'].update(retainedInputCount=0, retainedOutputCount=0)
                        rerun_ids.add(step['id'])
                        ok = False
                else:
                    prior_result = previous.get('result') if previous and not dependency_rerun else None
                    if dependency_rerun and has_mapped_outputs(step['method'], step['args'], previous['result']):
                        try:
                            if not dependent:
                                # A reusable producer changed after preflight.
                                raise ValueError('前序文件在续跑期间发生变化')
                            prior_result = dependent.expand(previous['result'], context)
                        except (AttributeError, KeyError, TypeError, ValueError, OSError, RuntimeError, OverflowError) as exc:
                            # Do not record an empty replacement for this step.
                            # Its original receipts remain reachable via resumeOfRunId.
                            failed = True
                            interruption = f'步骤「{step["name"]}」{dependency_review(previous["result"], exc)}'
                            break
                    step_run, result, ok = self._workflow_execute_step(step, context, prior_result, run_id=run_id)
                    rerun_ids.add(step['id'])
                if previous:
                    info = step_run.setdefault('resumeInfo', {'processedInputCount': None, 'retainedInputCount': None, 'retainedOutputCount': None})
                    info.update(sourceRunId=resume_sources[step['id']], reusedStep=bool(step_run.get('reused')))
                    if dependency_rerun and dependent:
                        info['reason'] = '前序步骤补齐文件，已核对原有成功项，仅处理未完成和新增的文件'
                    elif dependency_rerun:
                        info.update(processedInputCount=_recorded_input_count(result), retainedInputCount=0,
                                    retainedOutputCount=0, reason='前序依赖已重新执行，本步骤使用当前结果重新生成')
                if enabled:
                    # Keep the receipt in history for manual review. A branch
                    # using onError=continue must not bind to stale file paths.
                    if not ok and result.get('errorCode') in {'OUTPUT_CHANGED', 'EXPORT_REVIEW_REQUIRED'}:
                        context['steps'][step['id']] = {key: result.get(key) for key in ('code', 'errorCode', 'msg')}
                    else:
                        context['steps'][step['id']] = _copy(result)
                    _protect_step_history(step_run)
                # Commit the actual result locally before reporting it to a
                # separate task store. A failed callback must not lose it.
                run['steps'].append(step_run)
                if enabled:
                    publish_step_rows(task, offset, step['id'], step_run['result'], step_run['status'])
                with self._workflow_lock:
                    stored = self._workflow_find(self._workflow_data['runs'], run_id)
                    if stored:
                        stored.pop('_activeStep', None)
                        stored.update(_copy(run))
                    self._workflow_persist_locked()
                if step_run['status'] == 'canceled':
                    raise TaskCancelled(step_run['message'])
                # report_progress checks cancellation before the next step.
                partial = partial or step_run['status'] == 'partial'
                if step_run['status'] == 'partial' and step.get('onPartial') == 'stop':
                    break
                if not ok:
                    failed = True
                    if step['onError'] != 'continue':
                        break
        except TaskCancelled:
            failed = True
            run['status'] = 'canceled'
        except Exception:
            failed = True
            interruption = '工作流异常中断，请检查运行记录和已生成的文件'
        finally:
            run['endedAt'] = time.time()
            with self._workflow_lock:
                stored = self._workflow_find(self._workflow_data['runs'], run_id)
                if stored and failed:
                    _recover_active_step(run, stored.get('_activeStep'))
                completed = any(step['status'] in {'success', 'partial'} for step in run['steps'])
                partial = partial or (failed and completed)
                run['status'] = ('canceled' if run['status'] == 'canceled' else 'partial' if partial
                                 else 'failed' if failed else 'success')
                if interruption:
                    run['message'] = interruption
                if stored:
                    stored.clear()
                    stored.update(_copy(run))
                try:
                    self._workflow_persist_locked()
                except Exception:
                    # Keep the terminal state in memory. If unrelated records
                    # failed to serialize, save this run independently as well.
                    interruption = '工作流已停止，未能完整保存运行记录，请核对已生成的文件和存储空间'
                    run['message'] = interruption
                    if run['status'] != 'canceled':
                        partial = partial or completed
                        run['status'] = 'partial' if partial else 'failed'
                    if stored:
                        stored.update(message=interruption, status=run['status'])
                        try:
                            self._workflow_store.save_record('workflows', 'runs', stored, self._workflow_store_path)
                        except Exception:
                            pass  # The caller receives an explicit persistence error below.

        assets = list({asset['path']: asset for step in run['steps'] for asset in step.get('result', {}).get('outputAssets', [])}.values())
        if run['status'] == 'canceled':
            return api_error(interruption or '工作流已取消，已完成的结果已保留',
                             run=_copy(run), context=context, outputAssets=assets, errorCode='CANCELED')
        if interruption:
            return api_error(interruption, run=_copy(run), context=context, outputAssets=assets,
                             partial=partial or bool(assets), errorCode='WORKFLOW_INTERRUPTED')
        if partial:
            return api_success('工作流部分成功，请查看步骤记录', run=_copy(run), context=context, outputAssets=assets, partial=True)
        if failed:
            return api_error('工作流执行失败，请查看步骤记录', run=_copy(run), context=context, outputAssets=assets)
        return api_success('工作流执行完成', run=_copy(run), context=context, outputAssets=assets)

    def _workflow_trigger_preflight(self, kind, definition, workflow):
        if not workflow or not workflow.get('enabled', True):
            return api_error('关联的工作流已停用或不存在，请先确认工作流状态')
        inputs, watch = trigger_preflight_inputs(kind, definition)
        report = self.workflow_preflight({'steps': workflow.get('steps'), 'input': inputs, 'watch': watch})
        if not self._workflow_result_ok(report):
            return report
        if report.get('valid'):
            return None
        first = report['errors'][0]
        index = first.get('index')
        location = f'第 {index + 1} 步' if isinstance(index, int) else '工作流'
        return api_error(f'触发器无法启用，{location}的配置有误。{first["message"]}',
                         errorCode='WORKFLOW_PREFLIGHT_FAILED', errors=report['errors'],
                         errorCount=report['errorCount'], truncated=report['truncated'])

    def _workflow_save_trigger(self, kind, options):
        label = '定时任务' if kind == 'schedule' else '目录监听'
        try:
            self._workflow_ensure()
            workflow_id = str(options.get('workflowId') or '')
            trigger_id = _clean_id(options.get('id'), kind)
            key = self._workflow_trigger_key(kind)
            make_definition = schedule_definition if kind == 'schedule' else watch_definition
            input_data = self._workflow_input(options.get('input'), save_as=f'{label}的运行输入')
            with self._workflow_lock:
                workflow = self._workflow_find(self._workflow_data['workflows'], workflow_id)
                if not workflow:
                    return api_error('工作流不存在')
                definitions = self._workflow_data[key]
                current = self._workflow_find(definitions, trigger_id)
                trigger = make_definition(options, current, time.time(), trigger_id, input_data)
                if options.get('validateArguments') is True and trigger['enabled']:
                    issue = self._workflow_trigger_preflight(kind, trigger, workflow)
                    if issue:
                        return issue
                if trigger.get('lastError') in (_BAD_SCHEDULE, _BAD_WATCH, _WATCH_UNAVAILABLE):
                    trigger['lastError'] = ''
                self._workflow_data[key] = (
                    [trigger if entry is current else entry for entry in definitions] if current else [trigger, *definitions])
                try:
                    self._workflow_persist_locked()
                except Exception:
                    self._workflow_data[key] = definitions
                    raise
                if kind == 'watch' and (not current or any(
                        current.get(field) != trigger.get(field) for field in ('path', 'extensions', 'recursive', 'enabled'))):
                    self._workflow_watch_state.pop(trigger_id, None)
                return api_success(f'{label}已保存', **{kind: _copy(trigger)})
        except Exception as exc:
            return api_error(f'保存{label}失败：{exc}')

    def workflow_schedule_save(self, options: Dict | None = None):
        return self._workflow_save_trigger('schedule', options or {})

    def workflow_schedule_delete(self, options: Dict | str | None = None):
        return self._workflow_trigger_delete('schedules', options, '定时任务')

    def workflow_watch_save(self, options: Dict | None = None):
        return self._workflow_save_trigger('watch', options or {})

    def workflow_watch_delete(self, options: Dict | str | None = None):
        return self._workflow_trigger_delete('watches', options, '目录监听')

    @staticmethod
    def _workflow_trigger_key(kind: str) -> str:
        key = {'schedule': 'schedules', 'watch': 'watches'}.get(kind)
        if not key:
            raise ValueError('触发器类型必须是 schedule 或 watch')
        return key

    def workflow_trigger_set_enabled(self, options: Dict | None = None):
        try:
            self._workflow_ensure()
            options = options or {}
            kind = str(options.get('kind') or '')
            key = self._workflow_trigger_key(kind)
            item_id = str(options.get('id') or '')
            with self._workflow_lock:
                trigger = self._workflow_find(self._workflow_data[key], item_id)
                if not trigger:
                    return api_error('触发器不存在')
                enabled = bool(options.get('enabled', True))
                updates = {'enabled': enabled, 'updatedAt': time.time()}
                if enabled:
                    _reject_private_settings(trigger.get('input'), '旧触发器的运行输入')
                    if kind == 'schedule':
                        due, interval = _schedule_times(trigger)
                        if due <= updates['updatedAt']:
                            updates['nextRunAt'] = updates['updatedAt'] + interval
                    else:
                        _watch_delay(trigger)
                    if options.get('validateArguments') is True:
                        workflow = self._workflow_find(self._workflow_data['workflows'], trigger.get('workflowId'))
                        issue = self._workflow_trigger_preflight(kind, trigger, workflow)
                        if issue:
                            return issue
                previous = dict(trigger)
                trigger.update(updates)
                try:
                    self._workflow_persist_locked()
                except Exception:
                    trigger.clear()
                    trigger.update(previous)
                    raise
                if kind == 'watch':
                    self._workflow_watch_state.pop(item_id, None)
                snapshot = _copy(trigger)
            return api_success('触发器已启用' if snapshot['enabled'] else '触发器已停用', trigger=snapshot)
        except Exception as exc:
            return api_error(f'更新触发器失败：{exc}')

    def _workflow_dispatch_trigger(self, kind, snapshot, now, *, manual=False, path=None):
        key = self._workflow_trigger_key(kind)
        with self._workflow_lock:
            current = self._workflow_find(self._workflow_data[key], snapshot['id'])
            if not current or current.get('updatedAt') != snapshot.get('updatedAt'):
                return api_error('触发器已变更，未提交旧配置')
            if not manual and not current.get('enabled'):
                return api_error('触发器已停用')
            workflow = self._workflow_find(self._workflow_data['workflows'], current['workflowId'])
            available = bool(workflow and workflow.get('enabled', True))
            expected = workflow.get('updatedAt') if available else None
        try:
            if not available:
                raise ValueError('关联的工作流已停用或不存在')
            inputs, watch = trigger_inputs(kind, snapshot, path)
            source = ('manual:' if manual else '') + f'{kind}:{snapshot["id"]}'
            submission = self._workflow_submit(snapshot['workflowId'], inputs, source, watch,
                                               expected_updated_at=expected)
        except Exception as exc:
            submission = api_error(str(exc))
        if not isinstance(submission, dict):
            submission = api_error('未收到任务提交结果')
        with self._workflow_lock:
            stored = self._workflow_find(self._workflow_data[key], snapshot['id'])
            if stored and stored.get('updatedAt') == snapshot.get('updatedAt'):
                stored['lastRunAt' if kind == 'schedule' else 'lastEventAt'] = now
                stored['lastError'] = '' if self._workflow_result_ok(submission) else str(submission.get('msg') or '提交失败')[:500]
                stored['lastTaskId'] = submission.get('taskId') or ''
                if kind == 'watch':
                    stored['lastPath'] = str(path or '')
                self._workflow_persist_locked()
        return submission

    def workflow_trigger_run_now(self, options: Dict | None = None):
        try:
            self._workflow_ensure()
            options = options or {}
            kind = str(options.get('kind') or '')
            key = self._workflow_trigger_key(kind)
            item_id = str(options.get('id') or '')
            now = time.time()
            with self._workflow_lock:
                trigger = self._workflow_find(self._workflow_data[key], item_id)
                if not trigger:
                    return api_error('触发器不存在')
                snapshot = _copy(trigger)
            submission = self._workflow_dispatch_trigger(kind, snapshot, now, manual=True, path=options.get('filePath'))
            accepted = self._workflow_result_ok(submission)
            if not accepted:
                return api_error(
                    str((submission or {}).get('msg') or '立即运行失败'),
                    submission=_copy(submission),
                )
            return api_success('触发器已提交运行', submission=_copy(submission))
        except Exception as exc:
            return api_error(f'立即运行触发器失败：{exc}')

    def _workflow_trigger_delete(self, key: str, options: Dict | str | None, label: str):
        try:
            self._workflow_ensure()
            item_id = str(options.get('id') if isinstance(options, dict) else options or '')
            with self._workflow_lock:
                before = self._workflow_data[key]
                remaining = [item for item in before if not isinstance(item, dict) or item.get('id') != item_id]
                if len(remaining) == len(before):
                    return api_error(f'{label}不存在')
                self._workflow_data[key] = remaining
                try:
                    self._workflow_persist_locked()
                except Exception:
                    self._workflow_data[key] = before
                    raise
                if key == 'watches':
                    self._workflow_watch_state.pop(item_id, None)
            return api_success(f'{label}已删除')
        except Exception as exc:
            return api_error(f'删除{label}失败：{exc}')

    def _workflow_submit(self, workflow_id: str, input_data: Dict[str, Any], trigger: str, watch=None,
                         *, expected_updated_at=None):
        payload = {'id': workflow_id, 'input': input_data, 'trigger': trigger, 'watch': watch or {}}
        if expected_updated_at is not None:
            payload['expectedUpdatedAt'] = expected_updated_at
        submit = getattr(self, 'task_submit', None)
        if callable(submit):
            return submit({'method': 'workflow_run', 'args': [payload]})
        return self.workflow_run(payload)

    def _workflow_register_images(self, directory, images):
        """Called under the workflow lock. New watches establish their own baseline."""
        for watch in self._workflow_data['watches']:
            if (not isinstance(watch, dict) or not watch.get('enabled')
                    or not isinstance(watch.get('path'), str) or not isinstance(watch.get('id'), str)):
                continue
            state = self._workflow_watch_state.get(watch['id'])
            if state is None:
                continue
            root = Path(watch['path'])
            if directory == root or (watch.get('recursive') and root in directory.parents):
                state.setdefault('publishedImages', {}).update(images)

    @staticmethod
    def _workflow_scan(watch: Dict[str, Any]) -> Dict[str, tuple] | None:
        directory = Path(watch['path'])
        if not directory.is_dir():
            return None
        pattern = '**/*' if watch.get('recursive') else '*'
        output: Dict[str, tuple] = {}
        try:
            paths = directory.glob(pattern)
            for path in paths:
                if any(part.startswith('.') or part in {'node_modules', '__pycache__'} for part in path.relative_to(directory).parts):
                    continue
                if not path.is_file():
                    continue
                if not matches_file(watch, path):
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                output[str(path.resolve())] = watch_version(stat)
        except OSError:
            return None
        return output

    def _workflow_trigger_error(self, key, snapshot, message):
        """Record one trigger's fault once, without overwriting a concurrent edit."""
        with self._workflow_lock:
            stored = self._workflow_find(self._workflow_data[key], snapshot.get('id'))
            if not stored or stored.get('updatedAt') != snapshot.get('updatedAt'):
                return
            if stored.get('lastError') == message or (not message and stored.get('lastError') != _WATCH_UNAVAILABLE):
                return
            stored['lastError'] = message
            try:
                self._workflow_store.save_record('workflows', key, stored, self._workflow_store_path)
            except Exception:
                # Keep the error visible in memory for the next successful save.
                # A locked database must not stop unrelated trigger checks.
                pass

    def _workflow_tick_schedules(self, now: float) -> None:
        due = []
        with self._workflow_lock:
            for schedule in self._workflow_data['schedules']:
                if not isinstance(schedule, dict) or not schedule.get('enabled'):
                    continue
                try:
                    next_run, interval = _schedule_times(schedule)
                    if not schedule.get('id') or not schedule.get('workflowId'):
                        raise ValueError
                except ValueError:
                    self._workflow_trigger_error('schedules', schedule, _BAD_SCHEDULE)
                    continue
                if next_run <= now:
                    due.append((schedule, dict(schedule)))
                    schedule['nextRunAt'] = now + interval
            if due:
                try:
                    self._workflow_persist_locked()
                except Exception:
                    # No submissions have happened yet. Do not skip a whole
                    # interval simply because the schedule could not be saved.
                    for schedule, snapshot in due:
                        schedule.clear()
                        schedule.update(snapshot)
                        schedule['lastError'] = '保存运行计划失败，本次未提交，稍后自动重试'
                    return
        for _, snapshot in due:
            try:
                self._workflow_dispatch_trigger('schedule', snapshot, now)
            except Exception:
                self._workflow_trigger_error('schedules', snapshot, _SUBMISSION_UNKNOWN)

    def _workflow_tick_watches(self, now: float) -> None:
        with self._workflow_lock:
            watches = [dict(watch) for watch in self._workflow_data['watches']
                       if isinstance(watch, dict) and watch.get('enabled')]
        for watch in watches:
            try:
                self._workflow_tick_watch(watch, now)
            except (OSError, RuntimeError):
                self._workflow_trigger_error('watches', watch, _WATCH_UNAVAILABLE)
            except Exception:
                self._workflow_trigger_error('watches', watch, _BAD_WATCH)

    def _workflow_tick_watch(self, watch, now):
        if not watch.get('id') or not watch.get('workflowId'):
            raise ValueError(_BAD_WATCH)
        delay = _watch_delay(watch)
        with self._workflow_lock:
            before = self._workflow_watch_state.get(watch['id'], {}).get('publishedImages', {}).copy()
        current = self._workflow_scan(watch)
        if current is None:
            # Keep both the snapshot and any pending changes during an outage.
            self._workflow_trigger_error('watches', watch, _WATCH_UNAVAILABLE)
            return
        if watch.get('lastError') == _WATCH_UNAVAILABLE:
            self._workflow_trigger_error('watches', watch, '')
        current = {path: signature for path, signature in current.items() if path not in self._workflow_generated_paths}
        with self._workflow_lock:
            stored = self._workflow_find(self._workflow_data['watches'], watch['id'])
            if not stored or stored.get('updatedAt') != watch.get('updatedAt') or not stored.get('enabled'):
                return
            state = self._workflow_watch_state.get(watch['id'])
            if state is None:
                self._workflow_watch_state[watch['id']] = {'snapshot': current, 'pending': {}}
                return
            # Baseline only the exact files from this conversion. A concurrent
            # publication missed by the scan must survive until the next scan.
            versions = state.get('publishedImages', {})
            for path, version in list(versions.items()):
                if current.get(path) == version:
                    state['snapshot'][path] = version
                    state['pending'].pop(path, None)
                    versions.pop(path)
                elif before.get(path) == version:
                    versions.pop(path)
        previous, pending = state['snapshot'], state['pending']
        state['snapshot'] = current
        for path, signature in current.items():
            if previous.get(path) != signature:
                pending[path] = {'signature': signature, 'seenAt': now}
        for path in list(pending):
            candidate = pending[path]
            if path not in current:
                pending.pop(path, None)
                continue
            if current[path] != candidate['signature']:
                pending[path] = {'signature': current[path], 'seenAt': now}
                continue
            if now - candidate['seenAt'] < delay:
                continue
            # Submission may already have succeeded when recording its task ID
            # fails. Never blindly dispatch the same event again.
            pending.pop(path, None)
            try:
                self._workflow_dispatch_trigger('watch', watch, now, path=path)
            except Exception:
                self._workflow_trigger_error('watches', watch, _SUBMISSION_UNKNOWN)

    def _workflow_loop(self) -> None:
        while not self._workflow_stop_event.wait(1.0):
            now = time.time()
            for tick in (self._workflow_tick_schedules, self._workflow_tick_watches):
                try:
                    tick(now)
                except Exception:
                    # Keep either service available during a fault in the other.
                    continue

    def workflow_start(self):
        try:
            self._workflow_ensure()
            with self._workflow_lock:
                if self._workflow_thread and self._workflow_thread.is_alive():
                    return api_success('自动化服务已在运行', running=True)
                self._workflow_stop_event.clear()
                self._workflow_thread = threading.Thread(target=self._workflow_loop, name='ppx-workflows', daemon=True)
                self._workflow_thread.start()
            return api_success('自动化服务已启动', running=True)
        except Exception as exc:
            return api_error(f'启动自动化服务失败：{exc}')

    def workflow_stop(self):
        if not getattr(self, '_workflow_ready', False):
            return api_success('自动化服务未启动', running=False)
        self._workflow_stop_event.set()
        thread = self._workflow_thread
        if thread and thread.is_alive():
            thread.join(timeout=2.0)
        return api_success('自动化服务已停止', running=False)
