# 千问平台 — LiMo 适用模型速查

> 来源: [qianwenai.com/models](https://www.qianwenai.com/models)
> API: `https://dashscope.aliyuncs.com/api/v1`（OpenAI 兼容）
> 环境变量: `DASHSCOPE_API_KEY`

## 文本生成

| 模型 | 上下文 | 输入 ¥/M | 输出 ¥/M | 说明 |
|------|--------|---------|---------|------|
| **qwen4-max** | 1M | 10 | 30 | Qwen4 旗舰（2026-11-16），视觉+视频，思考档位 |
| **qwen4-35b-a3b** | 1M | — | — | Qwen4 开源 MoE（Apache-2.0），视觉+视频 |
| **qwen3.8-max-preview** | — | — | — | 上一代旗舰，复杂推理 |
| **qwen3.7-max** | 1M | 6 | 18 | 旗舰，智能体 |
| **qwen3.7-plus** | 1M | 1.6 | 6.4 | 均衡之选，多模态 |
| **qwen3.7-flash** | — | — | — | 快速低成本 |
| **qwen3.6-max** | 262K | 9 | 54 | vibe coding |
| **qwen3.6-plus** | 1M | 2 | 12 | 视觉语言 |
| **qwen-plus** | 1M | 0.8 | 2 | 低成本推理 |
| **qwen-turbo** | 131K | 0.3 | 0.6 | 极低成本 |
| **qwen-flash** | 1M | 0.15 | 1.5 | 最便宜 |

### 第三方文本模型

| 模型 | 输入 ¥/M | 输出 ¥/M | 上下文 | 说明 |
|------|---------|---------|--------|------|
| **deepseek-v4-pro** | 4.5–9 | 13.5–27 | 1M | 复杂推理，1.6T 参数（峰谷双档） |
| **deepseek-flash** | 1–2 | 4–8 | 1M | V4.1 Flash，**原生多模态**，284B/13B MoE（峰谷双档） |
| **kimi-k3** | 20 | 100 | 1M | 2.8T 参数，支持视觉 |
| **glm-5.2** | 8 | 28 | 1M | 长程任务 |
| **MiniMax-M3** | 4.2 | 16.8 | 1M | Coding + Agent |
| **MiniMax-M2.5** | 2.1 | 8.4 | 204K | 生产力场景 |

## OCR / 视觉

| 模型 | 输入 ¥/M | 输出 ¥/M | 上下文 | 说明 |
|------|---------|---------|--------|------|
| **qwen3-vl-flash** | 0.15 | 1.5 | 262K | 最快最便宜，小尺寸视觉 |
| **qwen3.5-flash** | 0.2 | 2 | 1M | 视觉 Flash，1M 上下文 |
| **vanchin/deepseek-ocr** | 0.216 | 0.216 | 8K | 第三方最低价 OCR |
| **qwen-vl-ocr-latest** | 0.3 | 0.5 | 38K | 纯 OCR，文档/表格/公式 |
| **qwen3.5-ocr** | 0.5 | 2 | 65K | 卡证票据信息抽取增强 |
| **qwen3.7-plus** | 1.6 | 6.4 | 1M | 视觉+文本一体化，推荐 |

## 语音识别 (ASR)

| 模型 | 单价 ¥/秒 | 说明 |
|------|-----------|------|
| **qwen3-asr-flash-realtime** | 0.00033 | 最新 LLM 架构 ASR |
| **qwen3-asr-flash** | 0.00022 | 文件转录 |
| **qwen3-asr-flash-filetrans** | 0.00022 | 大文件转录 |
| **paraformer-realtime-v2** | 0.00024 | 多语种+方言+热词，推荐 |
| **fun-asr** | 0.00022 | 30 语种，古诗词优化 |
| **fun-asr-flash-8k** | 0.00022 | 电话客服场景 |

## LiMo 推荐配置

| 场景 | 推荐模型 | 理由 |
|------|---------|------|
| 生成笔记（默认） | **deepseek-flash** | 默认 LLM（`llm.model.deepseek`），¥1~2/4~8/M（峰谷）高性价比，1M 上下文，原生多模态 |
| 生成笔记（dashscope 生态） | qwen3.7-plus | 多模态 · 日常推荐，标称 1M 上下文 |
| 省钱纯文本 | qwen-flash | ¥0.15/M，最便宜 |
| 低成本 OCR | qwen3-vl-flash | ¥0.15/M，小尺寸视觉，最快最便宜 |
| 文档 OCR | qwen-vl-ocr-latest | ¥0.3/M，文档/表格/公式（**OCR 默认绑定**） |
| 图片理解 | qwen3.7-plus | 视觉+文本一体化 |
| 语音转写 | paraformer-realtime-v2 | 方言支持最全 |
| 代码生成 | qwen3-coder-plus | 代码专用 |

> **能力标注说明**：LiMo 内置预设覆盖 qwen 系（dashscope）、deepseek、gpt、claude、gemini、glm、kimi 的部分模型，均内置 `capabilities` 与 `context_window`。能力位四类：`text` / `image`（图片理解、OCR 模型选择、图片处理用途筛选三处入口都读它）/ `document`（PDF 原件直传——**逐家查过官方文档才标**，dashscope 只有 qwen3.8 系在名单里，任何 qwen-vl / qwen3.5 视觉模型都**不在**）/ `reasoning`（思考档位可配）。**能力位只标查证过的，不要凭印象补标。**
> **内置预设 `context_window` 逐条取官方模型页的【上下文长度】列**（**不是**同页的「最大输出」列——两列分列且极易看错，填错会让对话预算按错误窗口切分）。⚠️ 此处曾写「保守设为 131072」，那是 2026-10-02 之前的旧口径，**早已不成立**：现为逐条实测值——dashscope 的 qwen3.5/3.6/3.7/3.8/4 系与 deepseek / gemini / kimi-k3 / glm-5.2·5.3 均为 1M，glm-4.7 200K，qwen-vl-max 与 qwen-turbo 131072，两条 OCR 为 38192 / 65536（高估尤其危险）。MiniMax、kimi-k2.7-code-highspeed 等未内置预设的模型需手动添加，优先复用预设标签，API 拉取到的新模型默认纯文本，可在设置页调整。
