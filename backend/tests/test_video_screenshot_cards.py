"""原片截图按勾选项输出，组合由内容分组，保留真实来源。"""

import asyncio
import json
from pathlib import Path
import pytest

from PIL import Image

from app.services import video_frame_selection as selection
from app.services.screenshot_cards import combine_sections
from app.services.video_screenshots import card_image
from app.utils.screenshot_marker import extract_screenshot_timestamps


def test_subsecond_marker_preserves_menu_state():
    assert extract_screenshot_timestamps("*Screenshot-[00:29.5]*") == [("*Screenshot-[00:29.5]*", 29.5)]


def test_full_caption_has_space_in_export():
    image = Image.new("RGB", (400, 600), "white")
    short = card_image([(image, "短配文")])
    long = card_image([(image, "完整配文" * 30)])
    assert long.height > short.height


def test_composition_uses_explicit_groups_and_keeps_originals(tmp_path):
    assets = tmp_path / "assets"
    assets.mkdir()
    for i in range(4):
        Image.new("RGB", (400, 220), (i * 50, 0, 0)).save(assets / f"screenshot_{i}.jpg")
    first = "## 操作\n步骤一\n![00:01](assets/screenshot_0.jpg)\n步骤二\n![00:02](assets/screenshot_1.jpg)\n"
    second = "## 另一操作\n![00:03](assets/screenshot_2.jpg)\n![00:04](assets/screenshot_3.jpg)\n"
    # 同章本身不构成组合理由。
    assert combine_sections(first + second, tmp_path) == first + second
    result = combine_sections("<!-- limo-screenshot-group: 第一次操作 -->\n" + first +
                              "<!-- /limo-screenshot-group -->\n<!-- limo-screenshot-group: 另一操作 -->\n" +
                              second + "<!-- /limo-screenshot-group -->", tmp_path)
    assert result.count("![组合截图]") == 2
    assert "limo-screenshot-group" not in result
    assert "步骤一" in result and "步骤二" in result
    assert len(list(assets.glob("screenshot_*.jpg"))) == 4
    assert len(list(assets.glob("screenshot-card-*.png"))) == 2




@pytest.mark.parametrize("scenario,expected_time,calls", [("match", 20.5, 3), ("retry", 21.5, 5), ("reject", None, 4)])
def test_selection_checks_candidate_times_and_counts_usage(monkeypatch, scenario, expected_time, calls):
    responses = [
        {"steps": [{"time": 20, "start": 18, "end": 22, "text": "展开菜单"}]},
        {"candidate": 5, "text": "选项已展开"},
        {"matches": scenario == "match", "text": "选项已展开" if scenario == "match" else "菜单未展开"},
    ]
    if scenario == "retry":
        responses += [{"candidate": 6}, {"matches": True, "text": "选项已展开"}]
    elif scenario == "reject":
        responses += [{"candidate": None}]
    replies = iter(responses)

    class LLM:
        model = "test-model"
        supports_vision = True

        def __init__(self, *_): pass

        async def call(self, _, **kwargs):
            kwargs["on_usage"]({"prompt_tokens": 10, "completion_tokens": 2})
            return json.dumps(next(replies))

        async def aclose(self): pass

    monkeypatch.setattr(selection, "LLMService", LLM)
    monkeypatch.setattr(selection, "media_info", lambda _: (34, 720, 960))
    monkeypatch.setattr(selection, "_grid", lambda *args: "data:image/jpeg;base64,test")
    result = asyncio.run(selection.select_frames("video.mp4", "测试正文", {}))
    assert result["steps"] == ([] if expected_time is None else [{"time": expected_time, "text": "选项已展开", "region": None}])
    assert result["usage"] == {"prompt_tokens": calls * 10, "completion_tokens": calls * 2}




def test_single_picture_and_semantic_group_have_captions(tmp_path, monkeypatch):
    assets = tmp_path / "assets"
    assets.mkdir()
    for index in range(3):
        Image.new("RGB", (400, 220), "green").save(assets / f"screenshot_{index}.jpg")
    calls = []
    from app.services import screenshot_cards
    original = screenshot_cards.card_image

    def capture(frames, title=""):
        calls.append((title, [caption for _, caption in frames]))
        return original(frames, title)

    monkeypatch.setattr(screenshot_cards, "card_image", capture)
    text = "## 展示\n![00:01](assets/screenshot_0.jpg)\n## 解释\n![00:02](assets/screenshot_1.jpg)\n![00:03](assets/screenshot_2.jpg)\n"
    result = combine_sections(text, tmp_path, [
        {"time": 1, "card": "处理前后对比", "text": "处理前的画面"},
        {"time": 2, "card": "处理前后对比", "text": "处理后的画面"},
        {"time": 3, "card": "最终作品", "text": "完成的作品"},
    ])
    assert result.count("![组合截图]") == 1
    assert "![00:03](assets/screenshot_2.jpg)" in result
    assert calls[0][0] == "处理前后对比" and len(calls[0][1]) == 2
    assert "处理后的画面" in calls[0][1][1]
    assert len(calls) == 1


def test_screenshot_checkbox_controls_formats():
    from app.routers.generate import _screenshot_formats
    assert _screenshot_formats([]) == []
    assert _screenshot_formats(["screenshot_card"]) == []
    assert _screenshot_formats(["screenshot"]) == ["screenshot"]
    assert _screenshot_formats(["screenshot", "screenshot_card"]) == ["screenshot", "screenshot_card"]


def test_local_source_copy_cleanup_keeps_original(tmp_path):
    from app.generation.content_preparer import ContentPreparer
    from app.generation.generator import Generator
    source = tmp_path / "source.mp4"
    source.write_bytes(b"original video")
    copied = ContentPreparer._download_video("", source_path=str(source))
    assert Path(copied).read_bytes() == source.read_bytes()
    assert Path(copied).parent != source.parent
    Generator._cleanup_video(copied)
    assert source.read_bytes() == b"original video"


def test_missing_source_reports_screenshot_failure():
    from app.generation.generator import _post_process_screenshots
    result = _post_process_screenshots("说明\n*Screenshot-[00:12]", None)
    assert "Screenshot-" not in result
    assert "截图生成失败（00:12）" in result
