"""RapidOCR 本地识别插件。"""

import os
from pathlib import Path

from app.core.deps import _venv_site_packages, probe_venv
from app.engines.plugin_loader import EnginePlugin

_VENV = Path(__file__).resolve().parent / "rapidocr" / ".venv"
_MODELS = (
    "ch_PP-OCRv4_det_infer.onnx",
    "ch_PP-OCRv4_rec_infer.onnx",
    "ch_ppocr_mobile_v2.0_cls_infer.onnx",
)


class RapidOCRPlugin(EnginePlugin):
    name = "rapidocr"
    category = "ocr"
    license = "Apache-2.0"
    display_name = "RapidOCR 本地 OCR"
    user_desc = "本机 CPU 识别中文和英文，识别时无需联网"
    python_version = "3.12"
    estimated_memory_mb = 320
    command = [
        "rapidocr/.venv/Scripts/python.exe" if os.name == "nt" else "rapidocr/.venv/bin/python3",
        "rapidocr/engine.py",
    ]

    def precheck(self):
        reason = probe_venv(_VENV, ("rapidocr_onnxruntime", "onnxruntime", "cv2"),
                            hint="在 设置 → 插件 里安装依赖")
        if reason:
            return reason
        if not any(all((site / "rapidocr_onnxruntime" / "models" / name).is_file() for name in _MODELS)
                   for site in _venv_site_packages(_VENV)):
            return "缺少 RapidOCR 模型文件，请重新安装插件依赖"
        return None
