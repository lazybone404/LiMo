"""模型响应和绑定契约的回归测试。"""

import asyncio
import json
from types import SimpleNamespace

import pytest

from app.llm import LLMService


@pytest.mark.parametrize("with_callback", [False, True])
def test_mixed_reasoning_chunk_keeps_json_body(with_callback):
    async def run():
        llm = LLMService({"llm": {"provider": "dashscope", "model": {"dashscope": "qwen3.7-plus"}}})

        async def create(**_):
            async def stream():
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                    reasoning_content="核对图片", content='{"1":'), finish_reason=None)], usage=None)
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                    reasoning_content=None, content='"A123"}'), finish_reason="stop")], usage=None)
            return stream()

        llm._client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        thoughts = []

        async def on_reasoning(text):
            thoughts.append(text)

        result = "".join([chunk async for chunk in llm.stream("识别图片", on_reasoning=on_reasoning if with_callback else None)])
        assert json.loads(result) == {"1": "A123"}
        assert thoughts == (["核对图片"] if with_callback else [])

    asyncio.run(run())
