# 画面字幕与对话用量：交接计划

状态：2026-12-09。画面字幕未实现；对话用量只完成了实时采集与显示。本文是给接手 agent 的工作单，设计细节在 [frame-subtitle.md](frame-subtitle.md)，进度快照在 [roadmap.md](roadmap.md)。

## 一、先读什么

1. [frame-subtitle.md](frame-subtitle.md)：触发条件、交互、执行者选择、状态、落点、文案、成本、验收。
2. [roadmap.md](roadmap.md) 的「转录 & 引擎」与「用量与成本」两节。
3. 本机实验目录 `_experiments/10-quote-card/`：原型、测量、PREFLIGHT-2026-12-09.md。⚠️ 该目录不入 git；换机器接手时这些文件不存在，关键结论本文已摘录。

## 二、已完成

- 对话用量第一阶段：`62bb4bc`。Agent 的三处模型调用都带 usage，`done` 事件带 `usage`；前端输入区显示本轮 token、会话累计与金额；费用折算收口 `frontend/src/lib/usage.ts`，两侧单价都配才给金额。
- 设计与决策文档：`f63197e`、`9ddacb5`、`a368974`、`806d728`、`73d992d`、`b786fe6`、`36e7b27`、`f3b0350`、`8216a3f`。
- 本地原型：字幕带检测、稳定帧选择、批量 OCR、`frame_subtitle.json` / `bands/`、OCR 拼图与金句卡、静音预检。
- 实测：16 分钟素材命中 352 条带、18 次 OCR、107 秒；逐字模糊素材稳定帧 CER 0（单帧 0.9 到 1.0）；RapidOCR 模型加载 0.25 秒、22 行 4.5 秒、RSS 108 MB。

## 三、已定决策，不要重开

- 画面字幕是**可选项**。导入永远成功；没有有效音轨时只提醒，不自动切走 ASR。
- 执行者由用户在识别动作里选：本地 OCR、云端 OCR、当前视觉模型。只列可用的；只有一个时不显示选择器；记住上次选择，但不做全局 OCR 设置。
- VAD 确定不做。它判断有没有人说话，会把音乐和轻语音误判成没有语音。
- 可选静音预检只挡几乎全程静音：ffmpeg `silencedetect`，`noise=-55dB:d=3`，占比达到 0.99 才拦；默认关，只用于付费云端 ASR。
- 本地引擎暂不做常驻与运行时池。接入约定只做 `precheck` 加可选的 `warmup` / `release`；插件声明 `estimated_memory_mb`；内存护栏等实测。
- 金句卡比例跟源视频走，横屏出横卡，竖屏出竖卡；3:4 等只作为预设，用 contain 或 cover，不用模糊填缝。
- 识别器看纯字幕带，人看卡；两者共用一次识别结果，不各跑一遍。
- 长视频不能只用一个 band。字幕位置会随场景变，必须窗口化检测。

## 四、待定，动手前先问用户

| # | 问题 | 建议 |
|---|---|---|
| 1 | 待转录原因怎么存 | sidecar（如 `{doc_dir}/transcribe-meta.json`），不动索引的九处落点 |
| 2 | 画面字幕长任务怎么跑 | 复用现有转录 SSE 与 `useStartTranscription`，不加 job kind |
| 3 | 对话用量是否继续做持久化与用量页 | 先只保留现实时 chip；持久化另立任务，定表结构 |
| 4 | 长视频 band 窗口 | 固定 60 秒窗口还是场景切换；建议先固定窗口，量一次再调 |
| 5 | 金句卡裁剪 | 第一版整条带加用户可调裁剪；不给 OCR 契约加文字框 |

## 五、工作分解

### 阶段 A：无音轨判定与提醒

落点：

- `backend/app/adapters/video.py` 或新的转录服务：`ffprobe` 判断音轨和字幕轨；没有音轨且没有字幕轨时走提醒路径。
- `backend/app/adapters/video.py::_transcribe`：现在 `segments` 为空直接抛 `FatalError("语音转写失败")`，把「引擎失败」和「引擎正常但没有语音」分开。后者不是失败，是待转录加原因。
- 原因存储按待定项 1 决定；走 sidecar 时读入口在 `get_transcript` 或 `QueryService`，前端 `DocEntry` 加字段。
- `frontend/src/components/preview/PendingTranscript.tsx`：加提醒与「尝试画面字幕识别」可选按钮；执行者选择器在阶段 B 完成后才有可执行目标，阶段 A 可以先只显示提醒和手动 SRT。
- `frontend/src/hooks/useStartTranscription.ts`：复用，不另写转录实现。
- 测试：无音轨、ASR 空片段、引擎失败三态分开；导入不弹窗；待转录原因可见。

验收：导入成功；没有有效音轨时只出现提醒；没有可用执行者时给手动 SRT；状态是 pending 加原因，不是失败，不是空正文。

### 阶段 B：窗口化 band 与稳定帧

落点：

- `_experiments/10-quote-card/detect_band.py` 的原型：按窗口（例如每 60 秒）或场景切换分别检测，输出 `[{start, end, band}]`；短窗口没有明显带时沿用上一段。
- 稳定帧选择：`_experiments/10-quote-card/stable_frames.py`；逐字出现时按掩码包围盒增长合并，短于 0.5 秒的过渡段丢掉。
- `frame_subtitle_service` 用窗口 band 和稳定帧，写 `frame_subtitle.json` 与 `bands/`。
- 测试素材：16 分钟完整素材已经验证单一 band 会漏掉 0.80 的段落；用它验收窗口化结果。
- 判据：16 分钟里位置偏上的句子不再被裁掉；逐字素材 CER 保持 0；检测耗时不超过 30 秒。

验收：长视频每个窗口的 band 都有记录；金句卡和 OCR 拼图使用对应窗口的 band；低置信度窗口能标出来。

### 阶段 C：接进 LiMo

落点：

- 新增 `backend/app/services/frame_subtitle.py`：编排抽帧、窗口 band、稳定帧、批量 OCR、契约与 bands；执行者按用户选择走已绑定 OCR / 本地 OCR 插件 / 视觉模型。
- `backend/app/routers/ingest.py` 或转录路由：新增可选识别入口，走现有 SSE 进度与取消；成功后写正文、`transcribeState="done"`、索引、来源 `frame_subtitle`。
- `backend/app/routers/capabilities.py`：新增 `frameSubtitle` 字段，列出可用执行者及是否出网/计费；前端不自己猜模型。
- `PendingTranscript`：提醒、可选按钮、执行者选择器、运行进度、低置信度提示。
- 批量：一条汇总，不逐条弹；批量动作用上次偏好或默认执行者。
- 测试：执行者选择、无可用执行者、OCR 失败、部分低置信度、索引写入、取消。

验收：用户点可选按钮后才识别；执行者可选且费用可见；成功后正文可搜；失败保持 pending 加原因；批量不逐条弹。

### 阶段 D：可选增强

- 本地 OCR 插件（RapidOCR）：`EnginePlugin`，进程外，`precheck` 报模型与依赖；没有文字框，卡走手动裁剪。
- 内存护栏：插件声明 `estimated_memory_mb`，空闲释放，超预算 LRU 驱逐；先量启动、RSS、并发输入延迟。
- 对话用量持久化与用量页；消息级 chip；cached / reasoning 展示。
- 可选静音预检开关。

## 六、关键落点与坑

- `transcribeState` 的九处落点：`RawTranscript`、`save_transcript`、`_transcript_index_entry`、`save_transcript_full`、`_rebuild_index`、`DOC_FIELDS`、`get_transcript`、`project_resource`、前端 `DocEntry`。加原因字段要一起改；走 sidecar 可以避开。
- `capabilities` 是「后端注册什么，前端列什么」的唯一来源；执行者列表必须从后端下发。
- `PendingTranscript` 与 `useStartTranscription` 是待转录的唯一入口，不要另写转录。
- `AgentRunner` 的用量有三处调用：非流式工具判定、普通流式、服务端工具流式。只改 `service.stream` 覆盖不到。流式末尾只带 usage 的 chunk 没有 `choices`，先取用量再跳过。
- 单一 band 在长视频上会静默裁字；这是接入前必须解决的阻塞。
- 逐字出现与切换模糊必须取稳定帧；直接取时间点那一帧只能拿到开头一两个字。
- `OCRResult` 没有文字框；插件路径拿不到框，卡第一版不要依赖它。
- 前端费用规则：两侧单价都配才显示金额，`priceIn ?? 0` 的低估已修，别再写回去。

## 七、验收清单

画面字幕：

- 导入无音轨视频不弹窗，文档进库，状态待转录。
- 没有有效音轨时只提醒，可选动作存在；没有执行者时给手动 SRT。
- 已配置执行者也不自动跑，用户点过才执行。
- 执行者可选，标明是否出网、是否计费；只有一个时不显示选择器。
- 逐字、模糊、顶部、画中画、长视频位置漂移都不漏句；低置信度可见。
- 失败是待转录加原因，不是失败，也不是空正文。

对话用量：

- 网关回 usage 时，`done` 带 usage，输入区显示本轮与会话累计。
- 网关不回 usage 时，界面不显示 0，也不报错。
- 只配一侧单价时只显示 token，不显示金额。
- 如果做了持久化，重开或切会话后仍能看到历史用量。

## 八、本地原型与工作区

- 原型在 `_experiments/10-quote-card/`：`detect_band.py`、`stable_frames.py`、`batch_ocr.py`、`frame_subtitle_service.py`、`ocr_sheet.py`、`card_from_bands.py`、`precheck_silence.py`、`cases/`、`results/`。该目录不入 git，换机器接手需要按文档重建，或在本机继续。
- 当前工作区有 `frontend/src-tauri/Cargo.toml` 的既有修改，以及仓库根的 `_*.html` / `_*.png` 原型文件；它们不属于本任务，不要顺手提交。
- 最近提交：`62bb4bc` 对话用量；`8216a3f` 稳定帧；`f3b0350` 时长估算；`36e7b27` VAD 与内存护栏；`b786fe6` 执行者选择。
