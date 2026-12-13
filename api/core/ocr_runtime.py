"""Find and load the installed RapidOCR models without using its download fallback."""
from __future__ import annotations

import hashlib
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

from api.core.context import TaskCancelled, checkpoint


class OcrUnavailable(RuntimeError):
    """A local dependency is missing or cannot be initialized."""


_PARTS = {'Det': '文字检测', 'Cls': '方向分类', 'Rec': '文字识别'}


def _require_file(path, label):
    if not path.is_file() or not path.stat().st_size:
        raise OcrUnavailable(f'缺少 RapidOCR {label}文件 {path.name}，请检查本地路径或修复完整安装包')


@lru_cache(maxsize=2)
def _manifest(path, modified, size):
    # Cache parsing only. Presence of the actual models is checked on every scan.
    from omegaconf import OmegaConf
    return OmegaConf.load(path)['onnxruntime']


def _packaged_model(catalog, part):
    # The pinned RapidOCR version maps PP-OCRv6 languages to one multilingual
    # model. Earlier versions (including the classifier) use a language prefix.
    version, task = part.ocr_version, part.task_type
    variants = catalog[version][task]
    if version == 'PP-OCRv6':
        return variants[f'multi_{version}_{task}_{part.model_type}']
    language = str(part.lang_type).strip().lower()
    for key, spec in variants.items():
        if key.startswith(language) and part.model_type in key:
            return spec
    raise OcrUnavailable('RapidOCR 配置与本地模型清单不匹配，请检查模型版本和语言')


def _local_models():
    """Read only local package metadata. Do not import OCR or initialize ONNX here."""
    try:
        package = find_spec('rapidocr')
        if not package or not package.origin or not find_spec('onnxruntime'):
            raise OcrUnavailable('缺少 RapidOCR 或 ONNX Runtime，请安装包含离线 OCR 组件的完整版本')
        from omegaconf import OmegaConf

        root = Path(package.origin).resolve().parent
        config = root / 'config.yaml'
        manifest = root / 'default_models.yaml'
        _require_file(config, '配置')
        _require_file(manifest, '模型清单')
        stat = manifest.stat()
        catalog = _manifest(manifest, stat.st_mtime_ns, stat.st_size)
        cfg = OmegaConf.load(config)
        directory = Path(cfg.Global.get('model_root_dir') or root / 'models').expanduser()
        models = {}
        for key, label in _PARTS.items():
            part = cfg[key]
            if part.engine_type != 'onnxruntime':
                raise OcrUnavailable('离线 OCR 需要本地 ONNX Runtime 模型，请检查识别引擎配置')
            if part.get('model_path'):
                path = Path(part.model_path).expanduser()
                digest = None  # Explicit custom models need not match a packaged model.
            else:
                spec = _packaged_model(catalog, part)
                path = directory / Path(spec.model_dir).name
                digest = spec.SHA256
            _require_file(path, label + '模型')
            models[key] = (path.resolve(), digest)
        dictionary = cfg.Rec.get('rec_keys_path')
        if dictionary:
            dictionary = Path(dictionary).expanduser().resolve()
            _require_file(dictionary, '字符字典')
        return config, models, dictionary
    except (OcrUnavailable, TaskCancelled, MemoryError):
        raise
    except Exception as exc:
        raise OcrUnavailable('无法读取 RapidOCR 本地配置，请检查组件及模型路径') from exc


def local_ocr_status():
    """A cheap availability hint. Integrity and model metadata are verified at load time."""
    try:
        _local_models()
    except OcrUnavailable as exc:
        return {'available': False, 'detail': str(exc)}
    return {'available': True, 'detail': '已找到 RapidOCR、ONNX Runtime 和本地模型文件'}


def load_local_ocr():
    """Called under OcrMixin's shared lock when the first page actually needs OCR."""
    config, models, dictionary = _local_models()
    try:
        params = {}
        for key, (path, expected) in models.items():
            checkpoint()
            if expected:
                digest = hashlib.sha256()
                with path.open('rb') as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b''):
                        checkpoint()
                        digest.update(chunk)
                if digest.hexdigest() != expected.lower():
                    raise OcrUnavailable(f'RapidOCR {_PARTS[key]}模型校验失败，请修复本地模型文件')
            # Passing an explicit path bypasses RapidOCR's automatic downloader.
            params[f'{key}.model_path'] = str(path)
        if dictionary:
            params['Rec.rec_keys_path'] = str(dictionary)

        from omegaconf import flag_override
        from rapidocr import RapidOCR
        from rapidocr.inference_engine.onnxruntime.main import OrtInferSession

        class LocalRapidOCR(RapidOCR):
            def _initialize(self, cfg):
                if any(cfg[key].engine_type.value != 'onnxruntime'
                       or cfg[key].get('model_path') != str(models[key][0]) for key in _PARTS):
                    raise OcrUnavailable('RapidOCR 识别引擎配置已改变，请重新检查本地模型')
                # RapidOCR can also fetch a character dictionary for custom
                # recognizers. Inspect the local session before reaching that
                # branch, then reuse this same session instead of loading twice.
                cfg.Rec.engine_cfg = cfg.EngineConfig.onnxruntime
                recognition = OrtInferSession(cfg.Rec)
                if not recognition.have_key() and not (
                        dictionary and cfg.Rec.get('rec_keys_path') == str(dictionary) and dictionary.is_file()):
                    raise OcrUnavailable('RapidOCR 识别模型未内置字符字典，请指定本地 rec_keys_path')
                with flag_override(cfg.Rec, 'allow_objects', True):
                    cfg.Rec.session = recognition.session
                checkpoint()
                super()._initialize(cfg)

        return LocalRapidOCR(config_path=str(config), params=params)
    except (OcrUnavailable, TaskCancelled, MemoryError):
        raise
    except Exception as exc:
        raise OcrUnavailable('RapidOCR 本地模型加载失败，请检查 ONNX Runtime 和模型文件是否匹配') from exc
