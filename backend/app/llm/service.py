"""
LLMService — 统一的 LLM 通信层

整个后端只有这一个地方创建 AsyncOpenAI 客户端。
内置：模型解析 · 流式/非流式 · 取消 · 续写 · 多模态检测 · 重试
"""

import asyncio
import logging
from typing import AsyncGenerator, Awaitable, Callable

from openai import AsyncOpenAI

from app.core.model_caps import has_capability
from app.core.model_resolver import resolve_llm_config
from app.core.provider_defaults import (
    KEYLESS_API_KEY_PLACEHOLDER,
    provider_requires_api_key,
)
from app.llm.errors import CancelledError, LLMError

logger = logging.getLogger(__name__)

MAX_TOKENS = 65536
_RETRY_COUNT = 2  # 网络错误重试次数

#: 「**关闭思考**」的 extra_body 形状 —— 全仓唯一一份。
#:
#: canonical 形式是 `thinking={"type": "disabled"}`（`reasoning_effort="none"` 亦可，
#: 但中间层（LiteLLM 等）不总是翻译它 —— 我们直连，用最稳的一种）。
#: ⚠️ 与 `reasoning_effort` **互为替代**（服务端校验拒绝同传），故 `stream()` 里写成
#: `elif`：两者绝不能同时出现在同一个 extra_body 里。
#: ⚠️ **抽成模块级常量、而不是内联在 `stream()` 里**：`agent/followup.py` 那条路径
#: **直调 `client.chat.completions.create`**、走不到本类的任何方法，却同样需要关掉思考
#: —— 把形状抄一份过去正是模式 #54（一份判据住多处，改一处漏一处，且两处行为分叉时
#: **都不报错**）。改形状（例如换成 `"none"`）时，引用它的两条路径必须同时生效。
#: ⚠️ 只读：`stream()` 用浅合并取值，调用方**不要**就地改内层 dict。
DISABLE_THINKING_EXTRA: dict = {"thinking": {"type": "disabled"}}

# 思考链回调签名：async (text: str) -> None
AwaitableCallable = Callable[[str], Awaitable[None]]

# 用量回调签名：sync (usage: dict) -> None
#
# ⚠️ 是**同步**回调（与 on_reasoning 的 async 不同）：调用点只做 `dict.update`，
# 没有 await 的必要；而同步回调可以在生成器的收尾处无条件调用，包括事件循环正在
# 退出的路径（`aclose()` 触发的 finally），async 回调在那里有「无法 await」的风险。
#
# 形状：`{"prompt_tokens": int, "completion_tokens": int}`，多轮续写时是**各轮之和**。
UsageCallback = Callable[[dict], None]


def build_document_block(document: dict) -> dict:
    """直传文档块 —— 两种形态的唯一住处。

    - `{"file_id": ...}`（DeepSeek Files API 引用）：消息里只有 id，文件已在服务端。
    - `{"filename", "data_uri"}`（base64 直传）：把整份文件塞进消息。

    ⚠️ `file_id` 走官方给的**扁平**形状 `{"type": "file", "file_id": ...}`，
    与 OpenAI 的 `{"file": {"file_id": ...}}` 嵌套形状不同 —— 别顺手「统一」成一种。
    """
    if document.get("file_id"):
        return {"type": "file", "file_id": document["file_id"]}
    return {
        "type": "file",
        "file": {
            "filename": document.get("filename", "document.pdf"),
            "file_data": document.get("data_uri", ""),
        },
    }


class LLMService:
    """统一的 LLM 通信层。构造时完成模型解析，后续只用 .stream() / .call()。

    用法:
        llm = LLMService(config, model_id=1417368505)
        async for chunk in llm.stream(prompt, cancel_event=ev):
            yield chunk
    """

    # 单次 LLM 请求的默认超时（秒）。调用方可按场景覆盖——例如勾选图表生成时
    # 输出更多（多张语义 JSON），需要更长的窗口，见 routers/generate.py 的 _gen_timeout。
    DEFAULT_REQUEST_TIMEOUT = 330.0

    def __init__(self, config: dict, model_id: int | None = None,
                 request_timeout: float = DEFAULT_REQUEST_TIMEOUT):
        # ── 模型解析（以前三个路由各自调 resolve_model）──
        # ⚠️ 必须走 `resolve_llm_config` 而不是只调 `resolve_model`：后者不处理
        # `model_id is None`（前端的「场景默认」）。此前这条短路让「场景默认模型」
        # 在生成侧**完全失效** —— 请求不传 model_id 时永远用 `llm` 里的兜底模型，
        # 且 capabilities 缺省 `["text"]`，思考档位 / PDF 直传 / 图片理解全部被
        # 误判为不支持。chat 路由自己补了 `scene_models.chat`，generate 没补，
        # 两条链因此分叉（模式 #54）。
        llm_cfg = resolve_llm_config(config, model_id)

        self.provider = llm_cfg.get("provider", "deepseek")
        self.model = llm_cfg.get("model", {}).get(self.provider, "deepseek-flash")
        self.api_key = llm_cfg.get("api_key", "")
        self.base_url = llm_cfg.get("base_url", {}).get(self.provider)
        self.capabilities = llm_cfg.get("capabilities", ["text"])

        # 回退 API key（从 providers 列表查找）
        if not self.api_key:
            from app.routers.model import _get_providers
            for p in _get_providers(config):
                if p["id"] == self.provider and p.get("api_key"):
                    self.api_key = p["api_key"]
                    self.base_url = p.get("base_url", "")
                    break

        # ── Key 格式检测：防止 DashScope Key 错配到 DeepSeek 等 ──
        self._warn_key_mismatch()

        # ⚠️ 这个值真正生效的地方是下面的 client property —— AsyncOpenAI 是**惰性构造**的，
        # 只改 __init__ 会「存了不用」（值进了实例属性但 property 里写死 330.0），
        # 超时一点没变且单测照样 PASS，只有端到端才暴露。两处必须同步。
        self._request_timeout = float(request_timeout)
        self._client: AsyncOpenAI | None = None

    def _warn_key_mismatch(self):
        """检测 API Key 格式与 provider 是否匹配，防止配置错乱"""
        if not self.api_key:
            return
        pk_prefix = self.api_key[:3] + "***" if len(self.api_key) > 3 else "***"
        url = (self.base_url or "").lower()

        mismatches = []
        if "dashscope" in url and not (self.api_key.startswith("sk-ws-") or self.api_key.startswith("sk-ht-")):
            mismatches.append(f"DashScope Key 通常以 sk-ws- 或 sk-ht- 开头，当前前缀 {pk_prefix}")
        if ("deepseek" in url or "api.deepseek" in url) and self.api_key.startswith("sk-ws-"):
            mismatches.append(f"疑似 DashScope Key（前缀 {pk_prefix}）被用于 DeepSeek，将导致 401")
        # ⚠️ 已知文案偏差（2026-10-02 记录，**不改逻辑**）：google 的 base_url 自本次起是
        #    OpenAI 兼容层 `.../v1beta/openai`，含 "openai" → 这条也会命中它，于是
        #    「用 DashScope Key 配 Google」会报「被用于 **OpenAI**」。
        #    触发条件是**真的配错了**（warning 的实质正确），只是厂商名说错；改判据为
        #    `api.openai.com` 会连带漏掉用户自配的含 "openai" 的中转地址，得不偿失。
        if ("openai" in url or "api.openai" in url) and self.api_key.startswith("sk-ws-"):
            mismatches.append(f"疑似 DashScope Key（前缀 {pk_prefix}）被用于 OpenAI，格式不匹配")
        if ("anthropic" in url or "api.anthropic" in url) and not self.api_key.startswith("sk-ant-"):
            mismatches.append(f"Anthropic Key 通常以 sk-ant- 开头，当前前缀 {pk_prefix}")

        for msg in mismatches:
            logger.warning("Key 格式异常: %s (provider=%s)", msg, self.provider)

    @property
    def client(self) -> AsyncOpenAI:
        if self._client is None:
            if not self.api_key and provider_requires_api_key(self.provider):
                raise LLMError(
                    f"缺少 API Key: provider={self.provider}",
                    provider=self.provider, model=self.model,
                )
            kwargs = {"api_key": self.api_key or KEYLESS_API_KEY_PLACEHOLDER,
                      "timeout": self._request_timeout, "max_retries": 0}
            if self.base_url:
                kwargs["base_url"] = self.base_url
            self._client = AsyncOpenAI(**kwargs)
            logger.info("LLM 客户端: provider=%s model=%s base_url=%s key_prefix=%s",
                       self.provider, self.model, self.base_url or "default",
                       self.api_key[:7] + "***")
        return self._client

    @property
    def supports_vision(self) -> bool:
        return has_capability(self.capabilities, "image")

    @property
    def supports_document(self) -> bool:
        """能否在消息里带 `file` 块（PDF 直传）。

        **按模型能力标注，不按 provider 判断**——同 supports_reasoning。
        ⚠️ 刻意不复用 `image` 位：它 gate 着「AI 分析图片」「OCR 模型选择」
        「图片处理用途筛选」三处入口，拿它代指 file 块会错误放开这些入口。
        ⚠️ 与 `ContentPreparer._run_doc_direct` 的 gate 是**同一判据**，
        两侧都走 `core/model_caps.has_capability`（P1-15 收敛，模式 #54）。
        """
        return has_capability(self.capabilities, "document")

    @property
    def supports_reasoning(self) -> bool:
        """是否认 reasoning_effort 参数。**按模型能力标注，不按 provider 判断**——
        provider 级硬编码会在新增支持该参数的渠道时前后端各改一处，
        与「能力位由模型标注」的既有原则相悖。"""
        return has_capability(self.capabilities, "reasoning")

    async def aclose(self) -> None:
        """关闭底层 AsyncOpenAI/httpx 连接池 — 每请求新建的 LLMService 用完调用，防常驻累积"""
        if self._client is not None:
            try:
                await self._client.close()
            except Exception:
                pass
            self._client = None

    # ── 核心方法 ──

    async def stream(
        self,
        prompt: str, *,
        image_urls: list[str] | None = None,
        document: dict | None = None,
        max_tokens: int = MAX_TOKENS,
        temperature: float = 0.7,
        max_continuations: int = 3,
        cancel_event: asyncio.Event | None = None,
        on_reasoning: AwaitableCallable | None = None,
        on_usage: UsageCallback | None = None,
        reasoning_effort: str | None = None,
        disable_thinking: bool = False,
    ) -> AsyncGenerator[str, None]:
        """流式 LLM 调用，每个 chunk 间检查 cancel_event。

        finish=length 时自动续写（追加"继续"→再请求）。

        on_reasoning：思考模型（deepseek-v4 等）的 reasoning_content 回调——
        推理链不混入正文，单独逐段回调，供前端展示"模型思考中"。

        on_usage：**传了才向服务端要用量**（`stream_options.include_usage`），流结束时
        以 `{"prompt_tokens", "completion_tokens"}` 回调一次，续写时是各轮之和。不传则
        请求形状与从前逐字节相同——这是刻意的：`include_usage` 少数兼容网关不认，
        不该让每一个调用点都冒着被拒的风险去换一份没人看的用量。
        ⚠️ 回调在**每轮流结束后**触发一次（usage chunk 只在流末尾到），取消时可能一次
        都不触发——那不是漏记，是服务端确实没给。

        reasoning_effort：思考强度（'low'/'high'/'max'，deepseek 专用）。
        仅对支持该参数的模型生效（qwen 等忽略 extra_body 未知字段）。
        文档：thinking 默认开启且 effort 默认 high——简单任务传 'low'
        可大幅缩短思考静默期（polished 整理是忠实转录任务，无需深度思考）。

        disable_thinking：**彻底关闭思考**（DeepSeek V4 系列思考默认开启）。用于
        结构化抽取这类「答案确定、推理无用」的任务——实测分类 90 篇时模型把整个
        8192 token 的输出预算**全烧在推理链上**，正文 0 字符。⚠️ 与 reasoning_effort
        **互斥**（服务端校验拒绝同传），故传它时不要再传 effort。非思考模型
        （qwen 等）会忽略该未知字段，无害。

        ⚠️ temperature 的效力取决于模型（2026-09-23 依官方「思考模式」页补注）：
        DeepSeek 思考模式下 temperature / presence_penalty / frequency_penalty
        **不报错但不生效**，而思考模式是默认开启的——故下方续写时的 temperature
        递减对 DeepSeek 实际是空操作（保留是为兼容非思考模式与其他厂商模型）。
        top_p 则相反：仅思考模式生效，且低于 0.95 的取值按 0.95 处理。

        document：文档直传块（`{"filename", "data_uri"}` 或 `{"filename", "file_id"}`，
        见 services/doc_understand.py 与 llm.service.build_document_block）。
        有它时**原件随消息发给模型**，prompt 里只有一句引用说明——这是「只发原文件」
        语义的落点，与 image_urls（图片走 image 能力）互不依赖。
        ⚠️ 直传模式下模型解析原件期间**一个 chunk 都不会到**（首包实测按 ~10s/MB 增长），
        调用方的 chunk 静默超时必须相应放宽，见 generate.py 的 chunk_timeout_for。
        """

        # ── 构建消息 ──
        # 三路互斥。**文档直传排在图片之前**：直传模式下 prompt 里没有正文，
        # 图片无处可嵌（prepare 已保证此时 image_urls=None），谁优先都不会错，
        # 但把「原件」放在前面语义更直白。
        if document:
            messages: list[dict] = [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                build_document_block(document),
            ]}]
            logger.info("LLM 文档直传流式: provider=%s model=%s filename=%s %s",
                        self.provider, self.model, document.get("filename", ""),
                        f"file_id={document['file_id']}" if document.get("file_id")
                        else f"data_uri_chars={len(document.get('data_uri', '')) // 1000}K")
        elif image_urls and self.supports_vision:
            content: list[dict] = [{"type": "text", "text": prompt}]
            for url in image_urls:
                content.append({
                    "type": "image_url",
                    "image_url": {"url": url, "detail": "auto"},
                })
            messages = [{"role": "user", "content": content}]
            total_img_chars = sum(len(u) for u in image_urls)
            logger.info("LLM 多模态流式: provider=%s model=%s images=%d img_chars=%dK",
                        self.provider, self.model, len(image_urls), total_img_chars // 1000)
        else:
            messages = [{"role": "user", "content": prompt}]
            logger.info("LLM 流式: provider=%s model=%s tokens=%d",
                        self.provider, self.model, max_tokens)

        # ── 多轮续写循环 ──
        # 用量累加器：每轮的 usage chunk（流末尾那一个）在这里汇总，回调时是总和。
        usage_total = {"prompt_tokens": 0, "completion_tokens": 0}
        for round_idx in range(max_continuations + 1):
            # 取消检查
            if cancel_event and cancel_event.is_set():
                logger.info("LLM 流式已被取消（第 %d 轮前）", round_idx)
                raise CancelledError()

            round_parts: list[str] = []
            finish_reason = None

            for attempt in range(_RETRY_COUNT + 1):
                _extra: dict = {}
                if disable_thinking:
                    # 关闭思考（DeepSeek V4 系列默认开启）——形状与理由见模块级
                    # DISABLE_THINKING_EXTRA（追问那条直调 SDK 的路径共用同一份）。
                    # ⚠️ 与 reasoning_effort **互斥**，故 elif：同传会被服务端校验拒绝。
                    _extra.update(DISABLE_THINKING_EXTRA)
                elif reasoning_effort:
                    # deepseek-v4 思考强度（extra_body 兼容 OpenAI SDK 未声明参数）
                    _extra["reasoning_effort"] = reasoning_effort
                _create_kwargs: dict = {
                    "model": self.model,
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": temperature,
                    "stream": True,
                    "extra_body": _extra or None,
                }
                if on_usage is not None:
                    # 只要用量的调用点才带这个字段（理由见 docstring）。
                    _create_kwargs["stream_options"] = {"include_usage": True}
                try:
                    stream = await self.client.chat.completions.create(**_create_kwargs)
                    break
                except Exception as e:
                    if on_usage is not None and "stream_options" in _create_kwargs:
                        # 少数兼容网关不认 stream_options 并直接 4xx。去掉它立刻重试
                        # 一次：损失的是用量记录，不是生成本身——不能因为「想记一下
                        # 花了多少」而让整次生成失败。之后照常按原有重试逻辑走。
                        logger.warning(
                            "LLM 流式带 stream_options 失败，去掉后重试: %s", str(e)[:120])
                        _create_kwargs.pop("stream_options", None)
                        try:
                            stream = await self.client.chat.completions.create(**_create_kwargs)
                            break
                        except Exception as e2:
                            e = e2
                    if attempt < _RETRY_COUNT:
                        # P1-14：重试退避期间检查取消——用户取消时不再多等 1~3s 退避
                        if cancel_event and cancel_event.is_set():
                            raise CancelledError()
                        logger.warning("LLM 流式连接失败（%d/%d），重试...: %s",
                                      attempt + 1, _RETRY_COUNT, str(e)[:80])
                        await asyncio.sleep(1.0 * (attempt + 1))
                        if cancel_event and cancel_event.is_set():
                            raise CancelledError()
                    else:
                        raise LLMError(
                            f"LLM 调用失败: {str(e)[:200]}",
                            provider=self.provider, model=self.model,
                        ) from e

            first_chunk = True
            async for chunk in stream:
                if first_chunk:
                    logger.info("LLM 首个 chunk 到达: provider=%s model=%s",
                               self.provider, self.model)
                    first_chunk = False
                # 每个 chunk 间检查取消
                if cancel_event and cancel_event.is_set():
                    logger.info("LLM 流式已被取消（第 %d 轮中，已生成 %d chars）",
                               round_idx, sum(len(p) for p in round_parts))
                    raise CancelledError()

                # usage 只出现在流末尾那个 chunk 上，而它**没有 choices** —— 必须在
                # 下面那条 `continue` 之前取，否则用量永远读不到且不报错。
                _u = getattr(chunk, "usage", None)
                if _u is not None:
                    usage_total["prompt_tokens"] += getattr(_u, "prompt_tokens", 0) or 0
                    usage_total["completion_tokens"] += getattr(_u, "completion_tokens", 0) or 0
                    for field, bucket in (("prompt_tokens_details", "cached_tokens"),
                                          ("completion_tokens_details", "reasoning_tokens")):
                        detail = getattr(_u, field, None)
                        value = detail.get(bucket) if isinstance(detail, dict) else getattr(detail, bucket, None)
                        if value is None and bucket == "cached_tokens":
                            value = getattr(_u, "prompt_cache_hit_tokens", None)
                        if value is not None:
                            usage_total[bucket] = usage_total.get(bucket, 0) + int(value)

                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
                # 思考链（deepseek-v4 reasoning_content）：不混入正文，单独回调供前端展示。
                # 注意：思考 chunk 无 content——若忽略它，anext 仍返回（连接活着），
                # 外层 chunk 间隔超时不会误判（仅"完全无任何 chunk"才超时）
                if delta and getattr(delta, "reasoning_content", None):
                    if on_reasoning is not None:
                        await on_reasoning(delta.reasoning_content)
                    # 同一片段可同时带思考与正文，不能丢掉其中的正文。
                if delta and delta.content:
                    round_parts.append(delta.content)
                    yield delta.content

                if choice.finish_reason:
                    finish_reason = choice.finish_reason

            total_chars = sum(len(p) for p in round_parts)
            logger.info("LLM 流式响应: %d chars, model=%s, finish=%s, round=%d",
                       total_chars, self.model, finish_reason, round_idx)
            # 本轮流已正常结束（usage chunk 已到），把**累计值**交出去：续写时下一轮
            # 还会再回调一次，调用方总是拿最后一次的值即为总和，不必自己相加。
            if on_usage is not None and (usage_total["prompt_tokens"]
                                         or usage_total["completion_tokens"]):
                on_usage(dict(usage_total))

            # 续写判断
            if finish_reason != "length" or round_idx >= max_continuations:
                break

            logger.info("LLM 续写第 %d 轮（本轮 %d chars）...", round_idx + 1, total_chars)
            messages.append({"role": "assistant", "content": "".join(round_parts)})
            messages.append({"role": "user", "content": "继续"})
            temperature = max(temperature * 0.8, 0.3)

    async def call(
        self,
        prompt: str, *,
        image_urls: list[str] | None = None,
        document: dict | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.1,
        max_continuations: int = 0,
        cancel_event: asyncio.Event | None = None,
        on_usage: UsageCallback | None = None,
        reasoning_effort: str | None = None,
        disable_thinking: bool = False,
    ) -> str:
        """非流式 LLM 调用——内部收集 stream() 的全部输出。

        process-image 用这个：max_tokens=4096, temperature=0.1, max_continuations=0。
        reasoning_effort：思考强度透传（参考文件摘要等忠实压缩类任务传 'low'，
        避开 DeepSeek 思考模式默认 effort=high 的数十秒静默期）。
        disable_thinking：**彻底关闭思考**（结构化抽取类任务，见 `stream()` 的同名参数）。
        on_usage：用量回调（形状与触发时机见 `stream()` 的同名参数）。
        """
        parts: list[str] = []
        async for chunk in self.stream(
            prompt,
            image_urls=image_urls,
            document=document,
            max_tokens=max_tokens,
            temperature=temperature,
            max_continuations=max_continuations,
            cancel_event=cancel_event,
            on_usage=on_usage,
            reasoning_effort=reasoning_effort,
            disable_thinking=disable_thinking,
        ):
            parts.append(chunk)
        return "".join(parts)
