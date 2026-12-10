# RapidOCR 本地 OCR

在 LiMo 的「设置 → 插件」安装 ZIP，按界面提示重启，再安装依赖。插件需要已安装的 Python 3.12。Windows 可用由 uv 管理的 Python 3.12，安装程序也会检查系统 Python。

安装依赖时需要访问 Python 软件包镜像。识别时由本机 CPU 运行，中文和英文模型随 RapidOCR 依赖安装。插件在待转录视频的「尝试画面字幕识别」里选择，也可用于已有的图片 OCR 入口。

RapidOCR ONNX Runtime 1.4.4 为 Apache-2.0。ZIP 包含 LiMo 插件声明和调用脚本，由插件环境安装 RapidOCR 及其模型。
