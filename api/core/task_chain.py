"""Turn confirmed file provenance into an editable workflow, never a replay."""
from __future__ import annotations

from pathlib import Path

from api.core.conversion_inputs import FORMAT_PATTERN, conversion_targets, format_token
from api.core.input_origins import path_identity, primary_paths
from api.core.operation_validation import canonical_arguments
from api.core.workflow_bindings import validate_step_dependencies, walk_bindings
from api.operations import OPERATIONS, validate_operation_args

_EXTERNAL_TEXT = {'text', 'content', 'redactText', 'watermarkText', 'topText', 'middleText', 'bottomText',
                  'rules', 'keyword', 'query', 'schemaText', 'groups', 'summary'}
_LISTS = {'files', 'tables', 'paths', 'directories', 'list'}
_UNSAFE_STATES = {'queued', 'running', 'canceling'}
_TASK_ONLY = {'dryRun', 'outputPath', 'preview', 'review', 'sourceVersion', 'reviewedPages'}
_APPROVED_SELECTION = {'file_batch_copy', 'file_batch_rename', 'file_auto_classify', 'file_decompress'}


def _check_scope(descriptor, args):
    """Do not silently turn a reviewed subset into a whole-directory operation."""
    if args.get('dryRun'):
        raise ValueError(f'{descriptor.label} 是预览记录，请先确认实际处理结果')
    if descriptor.id in _APPROVED_SELECTION and ('review' in args or '_retryInputs' in args):
        raise ValueError(f'{descriptor.label} 使用了指定条目，不能扩大为整批处理。请另建工作流并明确筛选范围')
    if descriptor.id == 'pdf_secure' and args.get('redactions'):
        raise ValueError('原任务包含固定坐标的永久遮盖区域，请在 PDF 工具中按新文档重新选区')
    if descriptor.id == 'image_batch_rename':
        review = args.get('review') or {}
        total = len(args.get('files') or [])
        positions = [item[0] for item in review.get('selected') or [] if isinstance(item, list) and len(item) == 2]
        if '_inputOrder' in args or (review and (review.get('count') != total or sorted(positions) != list(range(total)))):
            raise ValueError('仅处理部分图片的编号与原批次顺序有关，请在新工作流中重新配置命名规则')
    if '_retryPageNumbers' in args or '_retryPartNumbers' in args:
        raise ValueError('原任务只重试了部分页面或分组，请在工作流中明确选择要处理的范围')


def _path(value):
    return value.get('path') if isinstance(value, dict) else value


def _conversion_settings(args):
    """Collapse per-file choices only when all files of the same type agree."""
    targets = args.get('targets') or {}
    by_path, by_extension = conversion_targets(targets, pinned=True)
    invalid = '原转换任务的目标格式无法按扩展名复用，请在工作流编辑器中指定'

    def checked(value):
        if not isinstance(value, str) or not FORMAT_PATTERN.fullmatch(format_token(value)):
            raise ValueError(invalid)
        return format_token(value)

    choices = {key: checked(target) for key, target in by_extension.items()}
    if not by_path:
        return choices

    # Work only from the recorded names. The original files may have been
    # moved, and resolving network paths would block other queue operations.
    overrides = {}
    for key, target in by_path.items():
        identity = path_identity(key)
        value = checked(target)
        if not identity or (identity in overrides and overrides[identity] != value):
            raise ValueError(invalid)
        overrides[identity] = value

    used = set()
    for file in args.get('files') or []:
        name = _path(file)
        identity = path_identity(name)
        if not identity:
            raise ValueError(invalid)
        extension = format_token(Path(name).suffix)
        if not FORMAT_PATTERN.fullmatch(extension):
            raise ValueError(invalid)
        if identity in overrides:
            used.add(identity)
        # An unlisted input may still be using the common target. It must
        # not silently inherit the explicit choice of a different file.
        target = checked(overrides.get(identity, by_extension.get(extension, args.get('targetFormat'))))
        if extension in choices and choices[extension] != target:
            raise ValueError('同一种源格式采用了不同的逐文件目标，请分组保存或在工作流编辑器中指定')
        choices[extension] = target
    if not args.get('_resolvedFilesOnly') and used != overrides.keys():
        raise ValueError(invalid)
    return choices


class ChainPlanner:
    def __init__(self, lookup, allowed):
        self.lookup = lookup
        self.allowed = allowed
        self.steps = []
        self.visiting = set()
        self.completed = {}
        self.inputs = {}
        self.input_labels = []
        self.directories = {}
        self.notes = []
        self.details = []

    def note(self, message):
        if message not in self.notes:
            self.notes.append(message)

    def variable(self, step_id, field, value, *, position=None):
        kind, name = field['type'], field['name']
        directory = path_identity(value) if kind == 'directory' else None
        if directory and directory in self.directories:
            return self.directories[directory]
        key = step_id + '_' + name
        label = field['label']
        if position is not None:
            key += '_' + str(position + 1)
            label += ' ' + str(position + 1)
            kind = 'file'
        self.inputs[key] = [] if kind in _LISTS or field.get('jsonType') == 'array' else {}
        if kind not in _LISTS and kind not in {'json', 'mapping', 'mapping-number', 'object'}:
            self.inputs[key] = ''
        expression = '{{input.' + key + '}}'
        self.input_labels.append({'name': key, 'label': label, 'stepId': step_id})
        if directory:
            self.directories[directory] = expression
        return expression

    def references(self, task):
        paths = primary_paths(task['method'], task['args'])
        refs = {}
        for item in task.get('inputOrigins') or []:
            if item.get('validation') != 'primary-path-output-v1':
                continue
            key = path_identity(item.get('inputPath'))
            if not key or key not in paths or key != path_identity(item.get('sourceAssetPath')):
                continue
            source_id = item.get('sourceTaskId')
            source, positions = self.visit(source_id)
            if key not in positions:
                raise ValueError('来源记录已变更，无法确认上一任务的输出位置')
            reference = (source, positions[key], len(positions))
            if key in refs and refs[key] != reference:
                raise ValueError('同一输入关联了多个来源，无法确定应当使用哪次输出')
            refs[key] = reference
        return refs

    def primary(self, field, value, refs, step_id):
        def bind(ref):
            source, index, count = ref
            if count != 1:
                self.note('部分步骤按原输出顺序取指定文件。更换输入后，请复核输出数量及顺序。')
            return '{{steps.' + source + '.outputPaths.' + str(index) + '}}'

        if field['type'] == 'file':
            ref = refs.get(path_identity(_path(value)))
            return bind(ref) if ref else self.variable(step_id, field, value)
        if not isinstance(value, list):
            raise ValueError('原始文件列表格式不完整，请从工具页面重新配置')
        linked = [refs.get(path_identity(_path(item))) for item in value]
        if field['type'] != 'tables' and not any(isinstance(item, dict) for item in value):
            if not any(linked):
                return self.variable(step_id, field, value)
            first = linked[0]
            if first and len(value) == first[2] and all(
                    link and link[:2] == (first[0], index) for index, link in enumerate(linked)):
                return '{{steps.' + first[0] + '.outputPaths}}'
        result = []
        for index, (item, ref) in enumerate(zip(value, linked, strict=False)):
            path = bind(ref) if ref else self.variable(step_id, field, item, position=index)
            if field['type'] == 'tables' and not isinstance(item, dict):
                result.append({'path': path})
            elif isinstance(item, dict):
                # Page choices and sheet mappings belong to their original slots.
                row = {key: item[key] for key in ('pages', 'pageSpec', 'pageRange', 'sheet', 'headerRow', 'fieldMapping')
                       if key in item}
                if any(walk_bindings(row)):
                    raise ValueError('原任务的选页或表头包含模板表达式，请在工作流编辑器中手动设置')
                result.append({**row, 'path': path})
            else:
                result.append(path)
        return result

    def parameters(self, descriptor, source, refs, step_id):
        source = canonical_arguments(descriptor.id, source)
        _check_scope(descriptor, source)
        primary = {key.split('.')[0] for key in descriptor.primaryInputFields or []}
        args = {}
        for field in descriptor.fields:
            key, kind = field['name'], field['type']
            value = source.get(key)
            if key in _TASK_ONLY or kind == 'password':
                continue
            if key in primary and (value or field.get('required')):
                args[key] = self.primary(field, value, refs, step_id)
            elif value in (None, '', [], {}):
                # Preserve explicit empty lists such as disabled deduplication.
                if value is not None:
                    args[key] = value
            elif descriptor.id == 'format_center_convert' and key == 'targets':
                args[key] = _conversion_settings(source)
            elif kind in {'directory', 'file', 'files', 'paths', 'directories', 'tables'} or key in _EXTERNAL_TEXT or any(walk_bindings(value)):
                args[key] = self.variable(step_id, field, value)
            else:
                args[key] = value
        if descriptor.id == 'image_batch_rename':
            # This operation defaults to preview. A confirmed, complete selection
            # must actually produce files for the following step.
            args['dryRun'] = False
        if descriptor.tool == 'file' and source.get('keyword'):
            args['requireKeyword'] = True
            self.note('原操作按关键词筛选文件。运行前请填写筛选词，留空会停止执行。')
        if descriptor.tool == 'excel' and source.get('schemaText'):
            self.note('表头名称已设为可选输入。留空会读取当前工作簿的原表头，请核对排序、映射和分组字段。')
        if descriptor.id in {'image_batch_rename', 'file_batch_rename', 'file_auto_classify'}:
            self.note('链路含改名或分类操作，启用前请核对复制、移动及命名选项。')
        if descriptor.id == 'document_index_build':
            args.update(prune=False, rebuild=False)
        if descriptor.id == 'format_center_convert' and args.get('targets'):
            targets = set(args['targets'].values())
            if len(targets) == 1 and (not args.get('targetFormat') or format_token(args.get('targetFormat')) in targets):
                args['targetFormat'] = targets.pop()
                args.pop('targets')
        problems = validate_operation_args(descriptor.id, args)
        if problems:
            raise ValueError(f'{descriptor.label}：{problems[0]}')
        return args

    def visit(self, identity):
        if identity in self.completed:
            return self.completed[identity]
        if identity in self.visiting:
            raise ValueError('来源记录存在循环，无法生成工作流')
        if len(self.visiting) + len(self.completed) >= 100:
            raise ValueError('来源超过工作流的 100 步上限，请选择较短的链路')
        task = self.lookup(identity)
        if not task:
            raise ValueError('部分来源记录已清理，无法重建这段链路')
        method = task.get('method')
        descriptor = OPERATIONS.get(method)
        if not descriptor or method not in self.allowed:
            raise ValueError('链路中含有不支持自动运行的操作，无法完整保存')
        if task.get('status') in _UNSAFE_STATES:
            raise ValueError('请等原任务结束后再保存链路')
        if self.visiting and task.get('status') != 'success':
            raise ValueError(f'{descriptor.label} 未完整成功，重新处理后的文件顺序可能变化，请先核对该来源步骤')
        if task.get('retryable') is False:
            raise ValueError(f'{descriptor.label} 含有敏感、校对或已截断参数，请手动配置工作流')
        data = task.get('args') or []
        if not data or not isinstance(data[0], dict):
            raise ValueError(f'{descriptor.label} 的旧记录缺少原始参数')
        self.visiting.add(identity)
        refs = self.references(task)
        step_id = 'step' + str(len(self.steps) + 1)
        source = data[0]
        result = task.get('result')
        if method == 'excel_compare' and source.get('compareMode', 'legacy') == 'legacy':
            # A legacy form picked its first shared column automatically. Once
            # the result tells us which columns it used, keep that decision
            # explicit so a reordered workbook cannot silently change the key.
            summary = result.get('summary') if isinstance(result, dict) else None
            keys = summary.get('keyColumns') if isinstance(summary, dict) else None
            fields = summary.get('compareColumns') if isinstance(summary, dict) else None
            if (isinstance(keys, list) and keys and isinstance(fields, list)
                    and all(isinstance(column, str) and column for column in keys + fields)):
                source = {**source, 'compareMode': 'fields' if fields else 'keys',
                          'keyColumns': keys, 'compareColumns': fields}
                self.note('已按历史核对结果固定主键和比对范围。换表后请核对字段对应。')
            else:
                self.note('旧核对记录未保存实际列名，首次运行前请明确指定主键和比对范围。')
        args = self.parameters(descriptor, source, refs, step_id)
        self.steps.append({'id': step_id, 'name': descriptor.label, 'method': method, 'args': args,
                           'onPartial': 'stop', 'onError': 'stop'})
        parents = list(dict.fromkeys(ref[0] for ref in refs.values()))
        self.details.append({'id': step_id, 'label': descriptor.label, 'sources': parents, 'linked': len(refs)})
        outputs = result.get('outputPaths') if isinstance(result, dict) else None
        if not outputs:
            outputs = [item['path'] for item in task.get('outputs') or [] if item.get('kind') != 'directory']
        positions = {path_identity(path): index for index, path in enumerate(outputs)}
        if len(positions) != len(outputs) or None in positions:
            raise ValueError('来源输出位置不唯一，无法可靠还原文件顺序')
        self.visiting.remove(identity)
        self.completed[identity] = (step_id, positions)
        return self.completed[identity]

    def plan(self, identity):
        self.visit(identity)
        if len(self.steps) < 2:
            raise ValueError('没有可确认的来源步骤')
        validate_step_dependencies(self.steps)
        name = ' → '.join(step['name'] for step in self.steps)
        if len(name) > 120:
            name = f"{self.steps[0]['name']} → {self.steps[-1]['name']}（共 {len(self.steps)} 步）"
        return {
            'workflow': {'name': name, 'steps': self.steps, 'inputExample': self.inputs,
                         'description': '从已确认的本地任务来源生成。执行前请重新填写运行输入并检查步骤。'},
            'inputs': self.input_labels, 'steps': self.details, 'warnings': self.notes,
        }
