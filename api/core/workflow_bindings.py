"""Shared binding semantics for workflow execution and read-only inspection."""
import copy
import json
import re

BINDING = re.compile(r'\{\{\s*([a-zA-Z_][\w]*(?:\.[\w-]+)*)\s*\}\}')


class DeferredBinding(str):
    """The preflight pass has seen a reference to a not-yet-run producer."""


class ResolutionLimitError(ValueError):
    """An inspection exceeded its expansion budget; execution has no such default."""


def walk_bindings(value, path=''):
    if isinstance(value, dict):
        for key, item in value.items():
            escaped = key.replace('~', '~0').replace('/', '~1')
            yield from walk_bindings(item, f'{path}/{escaped}')
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from walk_bindings(item, f'{path}/{index}')
    elif isinstance(value, str):
        for match in BINDING.finditer(value):
            yield path, match.group(1)


def validate_step_dependencies(steps):
    """Refuse to start work if a named producer is missing or has been disabled."""
    active = set()
    for step in steps:
        if step.get('enabled') is False:
            continue
        for _, expression in walk_bindings(step.get('args')):
            parts = expression.split('.')
            if parts[0] == 'steps' and len(parts) > 1 and parts[1] not in active:
                raise ValueError(f'步骤 {step["id"]} 需要先启用并执行步骤 {parts[1]}，请检查顺序和引用')
        active.add(step['id'])
    if not active:
        raise ValueError('请至少启用一个步骤')


def lookup(context, expression):
    value = context
    for part in expression.split('.'):
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, (list, tuple)) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            raise ValueError(f'找不到工作流变量：{expression}')
    return copy.deepcopy(value)


def resolve(value, context, *, max_string_length=None):
    if isinstance(value, list):
        return [resolve(item, context, max_string_length=max_string_length) for item in value]
    if isinstance(value, dict):
        return {str(key): resolve(item, context, max_string_length=max_string_length) for key, item in value.items()}
    if not isinstance(value, str):
        return value
    full = BINDING.fullmatch(value)
    if full:
        return lookup(context, full.group(1))

    length = len(BINDING.sub('', value)) if max_string_length is not None else 0
    if max_string_length is not None and length > max_string_length:
        raise ResolutionLimitError('变量展开后的配置超过检查上限，请拆分工作流或减少重复引用')

    def replace(match):
        nonlocal length
        resolved = lookup(context, match.group(1))
        if isinstance(resolved, (dict, list)):
            text = json.dumps(resolved, ensure_ascii=False)
        else:
            text = '' if resolved is None else str(resolved)
        if max_string_length is not None:
            length += len(text)
            if length > max_string_length:
                raise ResolutionLimitError('变量展开后的配置超过检查上限，请拆分工作流或减少重复引用')
        return text

    return BINDING.sub(replace, value)
