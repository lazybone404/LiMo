# LiMo（沥墨）

粘贴链接或拖入文件，自动提取正文、语音转文字、生成 Markdown 笔记。

> 想先看看长什么样？[在线演示站](https://lazybone404.github.io/LiMo/) 里跑着一份完整的界面，文档、文件夹、搜索、主题、合成、对话都能点，不用安装、不用填 API Key。里面的内容是固定的演示数据，不会保存你的操作。

![主界面：左侧活动栏与导入面板、中间文档库、右侧预览区，支持从链接/文件/文本/图片导入](docs/images/overview.png)

## 能做什么

- 导入网页、RSS、arXiv、PDF、Word、PPT、Excel、EPUB、图片和音视频，自动提取正文。
- 视频默认只收纳，点「开始转录」再下字幕或语音转写；B 站、YouTube 和本地文件都支持。
- 用模型生成结构化笔记和整理版原文，可选图表、追问卡片、参考资料和联网检索。
- 视频笔记可附原片截图，或按论述生成“一张完整画面 + 后续字幕条”的拼图，相邻重复字幕条自动机械去重；画面字幕还支持按开始、结束节点截取并导出 PNG。
- 文档库支持嵌套文件夹、标签、全文搜索、语义检索、批量转录和批量生成。
- 多篇文档可以合并原文，也可以合成一篇对比综述。
- 阅读区支持多标签、折叠阅读、思维导图、字号与版式调节，以及 26 套配色、14 种基调、6 种纹理。
- 对话可以检索文档库、联网搜索、引用文档，支持深度联网和检索重排。
- 导出 Markdown、HTML、Word、PDF、ZIP、思维导图和对话记录，主题跟随预览。

完整的功能说明、快捷键和边界情况见 [使用手册](docs/user-guide.md)。

## 安装

### Windows 桌面版

从 [Releases](https://github.com/lazybone404/LiMo/releases) 下载 `.exe` 或 `.msi`，双击安装。自带 ffmpeg 和转录引擎，不需要 Python。装的是哪一种，应用内更新就下载哪一种；两种格式不要装在同一台机器上。

应用每隔一天自动检查更新，也可以在 设置 → 通用 → 应用更新 里手动检查。更新会中断正在跑的任务，有任务时按钮是禁用的。

启动失败时，失败屏会给出原因、退出码、日志末尾和复制按钮。详细排查见 [使用手册的安装与更新一节](docs/user-guide.md#安装与更新)。

### 开发环境

Python 3.12+、Node.js 18+。

```bash
bash start.sh
```

浏览器打开 `http://localhost:5173`。

### 命令行

后端依赖装好后（`pip install -e backend`）有只读命令行 `limo`。七条命令：`status`、`list`、`search`、`get`、`export`、`folders`、`doctor`。加 `--json` 得到机器可读输出。

### 接入 AI 编程助手（MCP）

安装版不需要 Python：

```bash
claude mcp add limo -- "<安装目录>\LiMoBackend.exe" --mcp
```

源码运行和 Cursor 配置见 [使用手册](docs/user-guide.md#接入-ai-编程助手mcp)。服务端只读，agent 不能导入、打标签或生成笔记。

## 首次使用

第一次启动有三屏引导：选阅读氛围、检测系统组件、填 API Key。之后在 设置 → 模型 & 引擎 里可以改。DeepSeek、OpenAI、DashScope 都支持。想在本机跑模型，装 Ollama 后选「Ollama（本地）」，Base URL 填 `http://localhost:11434`，Key 留空。

转录引擎里 bcut-asr 和 pypdfium2 不需要 Key；dashscope 的 OCR 和 ASR 需要 API Key。

## 插件

核心只保留轻量能力，依赖重或有协议风险的东西通过插件接入。在 设置 → 插件 里选 zip 安装，或把插件目录放进 `~/.limo/plugins/`，重启后端生效。插件分进程外和进程内两种形态；缺外部程序或模型文件时，卡片上会直接写「不可用」及原因。

## 更多

- [使用手册](docs/user-guide.md)
- [架构与模块职责](docs/architecture.md)
- [修改记录](docs/CHANGELOG.md)
- [插件开发与安装](docs/plugins.md)
- [打包发布](docs/BUILD.md)
- [上手教程（面向开发者与 agent）](docs/AGENT-ONBOARDING.md)
