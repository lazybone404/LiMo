"""对话用量累加与 done 事件形状（纯函数，不调模型）。"""
from types import SimpleNamespace

from app.llm.agent import _done_event, _has_usage, _merge_usage


def test_merge_usage_dict_and_details():
    sink: dict = {}
    _merge_usage(sink, {"prompt_tokens": 100, "completion_tokens": 20,
                        "prompt_tokens_details": {"cached_tokens": 40},
                        "completion_tokens_details": {"reasoning_tokens": 5}})
    assert sink == {"prompt_tokens": 100, "completion_tokens": 20,
                    "cached_tokens": 40, "reasoning_tokens": 5}


def test_merge_usage_accumulates_across_calls():
    sink: dict = {}
    _merge_usage(sink, {"prompt_tokens": 10, "completion_tokens": 2})
    _merge_usage(sink, SimpleNamespace(prompt_tokens=5, completion_tokens=3))
    assert sink["prompt_tokens"] == 15 and sink["completion_tokens"] == 5


def test_done_event_only_carries_usage_when_present():
    assert _done_event({}) == {"type": "done"}
    assert _done_event(None, cancelled=True) == {"type": "done", "cancelled": True}
    ev = _done_event({"prompt_tokens": 3, "completion_tokens": 1})
    assert ev == {"type": "done", "usage": {"prompt_tokens": 3, "completion_tokens": 1}}


def test_has_usage_ignores_zero():
    assert not _has_usage({})
    assert not _has_usage({"prompt_tokens": 0, "completion_tokens": 0})
    assert _has_usage({"completion_tokens": 1})
