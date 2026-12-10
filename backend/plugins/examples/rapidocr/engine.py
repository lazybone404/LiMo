"""用插件独立环境执行一次本地 OCR。"""

import contextlib
import json
import sys
from pathlib import Path


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    request = json.load(sys.stdin)
    marker = request.get("cancel_file")
    if marker and Path(marker).exists():
        return
    # 第三方库的诊断输出走 stderr，stdout 保留给插件协议。
    with contextlib.redirect_stdout(sys.stderr):
        from rapidocr_onnxruntime import RapidOCR

        rows, _ = RapidOCR()(request["file"])
    rows = rows or []
    if marker and Path(marker).exists():
        return
    print(json.dumps({
        "text": "\n".join(text for _, text, _ in rows),
        "confidence": min((float(score) for _, _, score in rows), default=0.0),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
