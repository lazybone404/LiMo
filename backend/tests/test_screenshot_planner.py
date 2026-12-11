import asyncio
import json

import pytest
from PIL import Image

from app.services.screenshot_planner import plan_screenshots
from app.generation.generator import _post_process_screenshots

RAW = json.dumps({"segments": [{"start": 1.5, "text": "导入"}, {"start": 8, "text": "设置参数"}]})
CONTENT = "## 演示\n\n先导入图像。\n\n然后设置参数。"


class LLM:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def call(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        kwargs["on_usage"]({"prompt_tokens": 30, "completion_tokens": 10, "cached_tokens": 0})
        return self.result


def test_independent_plan_places_and_groups_without_body_markers(tmp_path, monkeypatch):
    llm = LLM(json.dumps({"shots": [
        {"paragraph": 3, "candidate": 2, "caption": "设置参数", "group": "导入并设置"},
        {"paragraph": 2, "candidate": 1, "caption": "导入图像", "group": "导入并设置"},
    ]}))
    usage = {"prompt_tokens": 100, "completion_tokens": 20}
    planned = asyncio.run(plan_screenshots(llm, CONTENT, RAW, ["screenshot", "screenshot_card"], usage))
    assert len(llm.calls) == 1
    assert llm.calls[0][1]["max_continuations"] == 0
    assert "image_urls" not in llm.calls[0][1]
    assert usage == {"prompt_tokens": 130, "completion_tokens": 30, "cached_tokens": 0}
    assert planned.index("然后设置参数。") < planned.index("limo-screenshot-group")
    assert planned.index("Screenshot-[00:01.5]") < planned.index("Screenshot-[00:08]")
    video = tmp_path / "video.mp4"
    video.touch()

    def screenshot(video, folder, at, index):
        path = tmp_path / "assets" / f"screenshot_{index}.jpg"
        Image.new("RGB", (320, 180), "green").save(path)
        return str(path)

    monkeypatch.setattr("app.utils.video_helper.generate_screenshot", screenshot)
    rendered = _post_process_screenshots(planned, str(video), str(tmp_path), as_card=True)
    assert rendered.count("![组合截图]") == 1
    assert "Screenshot-" not in rendered and "limo-screenshot-group" not in rendered
    assert "先导入图像。" in rendered and "然后设置参数。" in rendered
    assert len(list((tmp_path / "assets").glob("screenshot-card-*.png"))) == 1


@pytest.mark.parametrize("response", ['not json', '{"shots":[{"paragraph":99,"candidate":1}]}',
                                      '{"shots":[{"paragraph":1,"candidate":99}]}'])
def test_invalid_plan_is_explicit_and_not_retried(response):
    llm = LLM(response)
    usage = {}
    result = asyncio.run(plan_screenshots(llm, CONTENT, RAW, ["screenshot"], usage))
    assert len(llm.calls) == 1
    assert "原片截图未生成" in result and "先导入图像。" in result
    assert "Screenshot-[" not in result
    assert usage["prompt_tokens"] == 30


def test_not_checked_or_no_time_axis_does_not_spend_tokens():
    llm = LLM("")
    assert asyncio.run(plan_screenshots(llm, CONTENT, RAW, [], {})) == CONTENT
    result = asyncio.run(plan_screenshots(llm, CONTENT, "plain text", ["screenshot"], {}))
    assert "没有可用的时间轴" in result
    assert llm.calls == []


def test_checked_frames_are_reused_as_only_candidates(tmp_path):
    video = tmp_path / "video.mp4"
    (tmp_path / "video.mp4.selection.json").write_text(json.dumps({"steps": [
        {"time": 6.3, "text": "菜单已展开", "card": "设置"},
    ]}), encoding="utf-8")
    llm = LLM('{"shots":[{"paragraph":2,"candidate":1,"caption":"菜单已展开"}]}')
    result = asyncio.run(plan_screenshots(llm, CONTENT, RAW, ["screenshot"], {}, video))
    request = json.loads(llm.calls[0][0].split("\n", 1)[1])
    assert request["candidates"] == [{"id": 1, "time": 6.3, "text": "菜单已展开", "group": "设置"}]
    assert "Screenshot-[00:06.3]" in result


def test_original_card_blocks_are_not_split_by_placement():
    body = "正文。\n\n<!-- limo-block:v1 type=\"alert\" -->\n\n提示正文\n\n<!-- /limo-block -->\n\n后续内容。"
    llm = LLM('{"shots":[{"paragraph":2,"candidate":1,"caption":"说明"}]}')
    result = asyncio.run(plan_screenshots(llm, body, RAW, ["screenshot"], {}))
    assert result.index("<!-- /limo-block -->") < result.index("Screenshot-[") < result.index("后续内容。")


def test_transcript_candidates_avoid_sentence_start_but_verified_frames_stay_exact():
    from app.services.screenshot_planner import _candidates
    raw = json.dumps({"segments": [{"start": 56.58, "end": 59.74, "text": "失业率8%"}]})
    assert _candidates(raw, None) == [{"time": 59.5, "text": "失业率8%"}]


def test_planning_notice_is_visible_to_stream_consumers():
    from app.routers.generate import _screenshot_notice
    llm = LLM('{"shots":[],"reason":"没有可用节点"}')
    content = asyncio.run(plan_screenshots(llm, CONTENT, RAW, ["screenshot"], {}))
    assert _screenshot_notice(content) == "原片截图未生成：没有可用节点。"


@pytest.mark.parametrize("checked,expected_calls", [(False, 1), (True, 2)])
def test_generator_has_separate_planning_call_and_merges_its_usage(tmp_path, checked, expected_calls):
    from app.generation.generator import Generator
    from types import SimpleNamespace

    class Model:
        provider = "test"
        model = "test-model"
        supports_reasoning = False
        calls = 0

        async def call(self, prompt, **kwargs):
            self.calls += 1
            kwargs["on_usage"]({"prompt_tokens": 30, "completion_tokens": 10})
            if self.calls == 1:
                return CONTENT
            return '{"shots":[{"paragraph":2,"candidate":1,"caption":"导入图像"}]}'

    async def prepare(*args, **kwargs):
        return RAW, None, None, None

    model = Model()
    generator = Generator(model, SimpleNamespace(prepare=prepare, doc_dir=str(tmp_path), store_root=str(tmp_path)),
                          SimpleNamespace(build=lambda *args, **kwargs: "正文任务"), {})
    result = asyncio.run(generator.generate(RAW, source_type="video", formats=["screenshot"] if checked else []))
    assert model.calls == expected_calls
    assert result.usage == {"input": expected_calls * 30, "output": expected_calls * 10}
    assert ("Screenshot-[" in result.content) == checked
