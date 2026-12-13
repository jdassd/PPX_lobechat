#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地文本处理与只读诊断。"""
from __future__ import annotations

import base64
import json
import re
import sys
from datetime import datetime, timezone
from typing import Dict

from api.core.context import TaskCancelled, TaskContext, current_context
from api.core.text_diff import compare
from api.core.text_json import json_error, load_json, process_json, render
from api.core.text_lines import process_lines, transform
from api.core.text_replace import replace_text
from api.core.worker import is_regex_replacement, run_in_worker
from api.utils import api_error, api_success


class TextTool:
    """文本工具"""

    @staticmethod
    def _validate(options: Dict | None) -> Dict:
        if options is None:
            return {}
        if not isinstance(options, dict):
            raise ValueError('参数格式错误')
        return options

    def text_format_json(self, options: Dict | None = None):
        try:
            message, payload = process_json(self._validate(options))
            return api_success(message, **payload)
        except json.JSONDecodeError as exc:
            return api_error(**json_error(exc))
        except RecursionError:
            return api_error('JSON 结构嵌套过深，请缩小处理范围')
        except (ValueError, TypeError) as exc:
            return api_error(f'JSON 处理失败：{exc}')

    def text_case_transform(self, options: Dict | None = None):
        try:
            opts = self._validate(options)
            content = opts.get('content') or ''
            if not isinstance(content, str):
                raise ValueError('请输入文本')
            result = transform(content, str(opts.get('mode') or 'upper').lower(), bool(opts.get('perLine')))
            return api_success('转换成功', result=result)
        except (ValueError, TypeError) as exc:
            return api_error(f'转换失败：{exc}')

    def text_deduplicate_sort(self, options: Dict | None = None):
        try:
            payload = process_lines(self._validate(options))
            return api_success('行频次统计完成' if 'frequency' in payload else '处理完成', **payload)
        except (ValueError, TypeError, AttributeError) as exc:
            return api_error(f'文本处理失败：{exc}')

    def text_batch_replace(self, options: Dict | None = None):
        try:
            opts = self._validate(options)
            if (getattr(self, '_host', None) and '--operation-worker' not in sys.argv
                    and is_regex_replacement('text_batch_replace', [opts])):
                # Run only enabled regex rules in a cancellable process. The worker
                # re-enters this method with --operation-worker and never spawns again.
                return run_in_worker('text_batch_replace', [opts], current_context() or TaskContext())
            return api_success('批量替换完成', **replace_text(opts))
        except TaskCancelled:
            raise
        except Exception as exc:
            return api_error(f'批量替换失败：{exc}')

    @staticmethod
    def _jwt_bytes(segment, label):
        if not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', segment):
            raise ValueError(f'{label} 不是有效的 Base64URL 数据')
        normalized = segment.rstrip('=')
        padding = '=' * (-len(normalized) % 4)
        if len(normalized) % 4 == 1 or ('=' in segment and segment != normalized + padding):
            raise ValueError(f'{label} 的 Base64URL 长度无效')
        return base64.urlsafe_b64decode(normalized + padding)

    def _decode_jwt_segment(self, segment, label):
        raw = self._jwt_bytes(segment, label)
        try:
            value = load_json(raw.decode('utf-8'))
        except (ValueError, RecursionError) as exc:
            raise ValueError(f'{label} 必须为有效的 UTF-8 JSON，且不能包含重复键') from exc
        if not isinstance(value, dict):
            raise ValueError(f'{label} 必须是 JSON 对象')
        return value, render(load_json(raw.decode('utf-8'), preserve_numbers=True))

    @staticmethod
    def _jwt_time_claim(value):
        try:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError('时间声明必须是数值')
            timestamp = float(value)
            parsed = datetime.fromtimestamp(timestamp, tz=timezone.utc)
            return {'valid': True, 'timestamp': timestamp, 'iso': parsed.isoformat()}
        except (TypeError, ValueError, OSError, OverflowError):
            return {'valid': False, 'value': value, 'iso': ''}

    def text_decode_jwt(self, options: Dict | str | None = None):
        """Read locally supplied JWT metadata without attempting signature verification."""
        try:
            token = options if isinstance(options, str) else str(self._validate(options).get('token') or '')
            token = re.sub(r'^(?:authorization[ \t]*:[ \t]*)?bearer[ \t]+', '', token.strip(), flags=re.I)
            if not token:
                raise ValueError('请输入 JWT')
            if len(token) > 256_000:
                raise ValueError('JWT 超过 256 KB 限制')
            segments = token.split('.')
            if len(segments) != 3:
                raise ValueError('JWT 必须包含 header、payload 和 signature 三段')
            header, header_text = self._decode_jwt_segment(segments[0], 'Header')
            payload, payload_text = self._decode_jwt_segment(segments[1], 'Payload')
            signature_size = len(self._jwt_bytes(segments[2], 'Signature')) if segments[2] else 0

            checked = datetime.now(timezone.utc)
            now = checked.timestamp()
            claims = {key: self._jwt_time_claim(payload[key]) for key in ('iat', 'nbf', 'exp') if key in payload}
            times = {key: item['timestamp'] for key, item in claims.items() if item['valid']}
            invalid = [key for key, item in claims.items() if not item['valid']]
            expired = 'exp' in times and times['exp'] <= now
            not_yet_valid = 'nbf' in times and times['nbf'] > now
            issued_in_future = 'iat' in times and times['iat'] > now + 300
            reversed_window = ('exp' in times and
                               (('nbf' in times and times['nbf'] >= times['exp'])
                                or ('iat' in times and times['iat'] > times['exp'])))
            algorithm = str(header.get('alg') or '')
            warnings = ['本工具只解码内容，不验证签名真实性。']
            if not algorithm:
                warnings.append('Header 没有声明签名算法。')
            if not signature_size or algorithm.lower() == 'none':
                warnings.append('未携带可验证签名。')
            if invalid:
                warnings.append('、'.join(invalid) + ' 应为有效的 Unix 秒数，请检查类型和单位。')
            if reversed_window:
                warnings.append('过期时间与签发或生效时间的顺序矛盾。')
            if expired:
                warnings.append('已超过 exp 声明的有效期。')
            if not_yet_valid:
                warnings.append('尚未到达 nbf 声明的生效时间。')
            if issued_in_future:
                warnings.append('iat 时间比本机时间晚超过 5 分钟。')
            if 'exp' not in payload:
                warnings.append('Payload 没有 exp 声明，无法判断过期时间。')

            return api_success(
                'JWT 解码完成（签名未验证）', header=header, payload=payload,
                headerText=header_text, payloadText=payload_text,
                algorithm=algorithm, tokenType=str(header.get('typ') or ''),
                signaturePresent=bool(signature_size), signatureBytes=signature_size, signatureVerified=False,
                claimTimes=claims, expired=expired, notYetValid=not_yet_valid, issuedInFuture=issued_in_future,
                invalidTimes=bool(invalid or reversed_window), warnings=warnings, checkedAt=checked.isoformat(),
                remainingSeconds=times['exp'] - now if 'exp' in times else None,
            )
        except Exception as exc:
            return api_error(f'JWT 解码失败：{exc}')

    def text_compare(self, options: Dict | None = None):
        try:
            return api_success('文本比较完成', **compare(self._validate(options)))
        except (ValueError, TypeError, OverflowError) as exc:
            return api_error(f'文本比较失败：{exc}')
